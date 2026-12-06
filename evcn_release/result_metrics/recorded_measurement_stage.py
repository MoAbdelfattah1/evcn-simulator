"""Calculate reported Simulator means from a verified recorded-measurement stage.

This adapter is deliberately separate from the native/raw adapters.  Its inputs
are already measured service sums, selected interval projections and, for the
six-district case, the original isolated-area electrical replay.  It does not
regenerate vehicle events, replay charging, or execute a grid simulation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import warnings

import numpy as np
import pandas as pd

from . import simulator_grid_mean_core as six_grid
from . import simulator_mean_core as six_table
from .berlin_reported_mean import (
    BE_ON,
    H as BERLIN_H,
    NAMES as BERLIN_NAMES,
    RESP as BERLIN_RESP,
    SEEDS as BERLIN_SEEDS,
    STEPS as BERLIN_STEPS,
    WIN as BERLIN_WIN,
    group_uf,
    table_rows,
    write_curves,
)
from .simulator_reported_mean import _dump


ROOT = Path(__file__).resolve().parents[1] / "resources"
IDENTITY = ROOT / "recorded_measurement_stage" / "input_identity.json"
SERVICE_KEYS = ("wS", "wN", "rN", "rS", "tow_n")


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _safe_file(root: Path, relative: str) -> Path:
    value = PurePosixPath(relative)
    if value.is_absolute() or ".." in value.parts:
        raise ValueError("Invalid recorded-measurement input identifier.")
    path = root.joinpath(*value.parts)
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Missing or invalid recorded-measurement file: {relative}")
    return path


def _verify_files(root: Path, profile: dict, role: str) -> dict:
    checked = {}
    for relative, expected in profile[role].items():
        path = _safe_file(root, relative)
        actual = _digest(path)
        if actual != expected:
            raise ValueError(f"Recorded-measurement identity differs: {relative}")
        checked[relative] = actual
    return checked


def _resource(relative: str) -> Path:
    path = (ROOT / relative).resolve()
    if not path.is_file() or not path.is_relative_to(ROOT.resolve()):
        raise ValueError(f"Missing packaged configuration: {relative}")
    return path


def _validate_descriptor(root: Path, profile: dict, source_example: dict) -> dict:
    descriptor = json.loads(_safe_file(root, "COMPACT_STAGE_DESCRIPTOR.json").read_text())
    if descriptor.get("schema") != "simulator-measured-stage-portable-proposal-v1":
        raise ValueError("Unsupported recorded-measurement descriptor schema.")
    if descriptor.get("case") != profile["case"]:
        raise ValueError("Recorded-measurement case does not match the selected route.")
    runs = descriptor.get("runs")
    expected = {run["id"]: run for run in source_example["runs"]}
    if not isinstance(runs, dict) or set(runs) != set(expected) or descriptor.get("run_count") != len(expected):
        raise ValueError("Recorded-measurement run membership does not match the selected study ensemble.")
    for run_id, entry in runs.items():
        selected = expected[run_id]
        if entry.get("seed") != selected.get("seed") or entry.get("family") != selected.get("family"):
            raise ValueError(f"Recorded-measurement run identity differs: {run_id}")
        if entry.get("configuration_resource") != selected.get("configuration"):
            raise ValueError(f"Recorded-measurement configuration binding differs: {run_id}")
        config_path = _resource(entry["configuration_resource"])
        if entry.get("configuration_sha256") != selected.get("configuration_sha256") or _digest(config_path) != entry["configuration_sha256"]:
            raise ValueError(f"Recorded-measurement configuration hash differs: {run_id}")
        config = json.loads(config_path.read_text())
        clock = entry.get("clock_metadata") or {}
        for key in ("num_days", "warmup_days", "time_step_minutes"):
            if clock.get("simulation", {}).get(key) != config.get("simulation", {}).get(key):
                raise ValueError(f"Recorded-measurement simulation clock differs: {run_id}/{key}")
        for key in ("enabled", "injection_day", "outage_start_hour", "outage_duration_h", "outage_districts"):
            if clock.get("outage", {}).get(key) != config.get("outage", {}).get(key):
                raise ValueError(f"Recorded-measurement outage clock differs: {run_id}/{key}")
    return descriptor


def _load_service(path: Path, prefix: str, count: int, expected_steps: np.ndarray) -> dict:
    with np.load(path, allow_pickle=False) as stored:
        expected_keys = {"steps", *{f"{prefix}{i}_{key}" for i in range(1, count + 1) for key in SERVICE_KEYS}}
        if set(stored.files) != expected_keys:
            raise ValueError(f"Recorded service-sum members differ: {path}")
        steps = np.asarray(stored["steps"], float)
        if not np.array_equal(steps, expected_steps):
            raise ValueError(f"Recorded service grid differs: {path}")
        result = {}
        for i in range(1, count + 1):
            result[i] = {}
            for key in SERVICE_KEYS:
                values = np.asarray(stored[f"{prefix}{i}_{key}"], float)
                if values.shape != steps.shape or not np.isfinite(values).all():
                    raise ValueError(f"Invalid recorded service array: {path}/{prefix}{i}_{key}")
                result[i][key] = values
    return result


def _load_projection(root: Path, entry: dict) -> pd.DataFrame:
    path = _safe_file(root, entry["selected_aggregates"])
    if _digest(path) != entry["selected_aggregate_sha256"]:
        raise ValueError(f"Selected aggregate projection differs: {path}")
    frame = pd.read_csv(path, low_memory=False)
    if list(frame.columns) != entry["columns"] or len(frame) != entry["row_count"]:
        raise ValueError(f"Selected aggregate projection schema differs: {path}")
    return frame


def _service_object(root: Path, run_id: str, entry: dict, prefix: str, count: int, steps: np.ndarray) -> dict:
    values = _load_service(_safe_file(root, entry["service_sums"]), prefix, count, steps)
    return {"res": values, "info": {"stage": "verified recorded service sums", "run": run_id}}


def _six_aggregate(frame: pd.DataFrame, clock: dict) -> pd.DataFrame:
    warm = int(clock["simulation"]["warmup_days"])
    values = frame[frame.day > warm].copy()
    values["rel_day"] = values.day - warm
    values["t"] = (values.rel_day - 1) * 24.0 + values.hour_of_day
    values["uf_ok"] = values.uf
    outage = clock["outage"]
    if outage.get("enabled"):
        start = (int(outage["injection_day"]) - 1 - warm) * 24.0 + float(outage["outage_start_hour"])
        end = start + float(outage["outage_duration_h"])
        dark = values.district_id.isin(outage["outage_districts"]) & (values.t >= start) & (values.t < end)
        values["uf_ok"] = values.uf.where(~dark)
    return values


def _six_uf(outage: pd.DataFrame, normal: pd.DataFrame) -> dict:
    profile = normal.groupby(["day_type", "time_bin", "district_id"]).uf.mean()
    result = {}
    for district in range(1, 7):
        values = outage[outage.district_id == district].sort_values("t")
        baseline = np.array([profile.get((day_type, int(time_bin), district), np.nan)
                             for day_type, time_bin in zip(values.day_type, values.time_bin)])
        increase = np.maximum(0.0, 100.0 * (values.uf_ok.to_numpy(float) - baseline) / np.maximum(baseline, 0.05))
        result[district] = {
            "t_uf": values.t.to_numpy(np.float32),
            "uf_inc": increase.astype(np.float32),
        }
    return result


def _berlin_aggregate(frame: pd.DataFrame, clock: dict) -> tuple[pd.DataFrame, dict, float]:
    required = {"day", "day_type", "district_id", "time_bin", "hour_of_day", "uf", "num_chargers",
                "nvd_delta", "tlr", "nvd_valid", "tlr_valid"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Berlin projection lacks required columns: {sorted(required - set(frame.columns))}")
    values = frame[frame.district_id > 0].copy()
    if set(values.district_id.unique()) - set(range(1, 59)):
        raise ValueError("Berlin projection requires the original 58 planning-area IDs.")
    grid = {metric: np.full((58, len(BERLIN_H)), np.nan) for metric in ("nvd_delta", "tlr")}
    values.loc[~values.nvd_valid.astype(bool), "nvd_delta"] = np.nan
    values.loc[~values.tlr_valid.astype(bool), "tlr"] = np.nan
    hours = (values.day - 1) * 24 + values.time_bin / 2.0
    indices = np.round(hours * 2).astype(int).to_numpy()
    valid = (indices >= 0) & (indices < len(BERLIN_H))
    areas = values.district_id.to_numpy(int) - 1
    for metric in grid:
        grid[metric][areas[valid], indices[valid]] = values[metric].to_numpy(float)[valid]
    warm = int(clock["simulation"]["warmup_days"])
    values = values[values.day > warm].copy()
    values["rel_day"] = values.day - warm
    values["t"] = (values.rel_day - 1) * 24.0 + values.hour_of_day
    values["uf_ok"] = values.uf
    outage = clock["outage"]
    if outage.get("enabled"):
        start = (int(outage["injection_day"]) - 1 - warm) * 24.0 + float(outage["outage_start_hour"])
        end = start + float(outage["outage_duration_h"])
        dark = values.district_id.isin(outage["outage_districts"]) & (values.t >= start) & (values.t < end)
        values["uf_ok"] = values.uf.where(~dark)
    else:
        start = BE_ON - warm * 24.0
    return values, grid, start


def _compare_frames(actual: Path, expected: Path) -> dict:
    left, right = pd.read_csv(actual), pd.read_csv(expected)
    if list(left.columns) != list(right.columns) or len(left) != len(right):
        return {"matches": False, "reason": "columns or row count differ"}
    for column in left.columns:
        a, b = left[column], right[column]
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            if not np.allclose(a.to_numpy(float), b.to_numpy(float), rtol=0.0, atol=1e-12, equal_nan=True):
                return {"matches": False, "reason": f"numeric values differ in {column}"}
        else:
            av, bv = a.fillna("<NA>").astype(str).to_numpy(), b.fillna("<NA>").astype(str).to_numpy()
            if not np.array_equal(av, bv):
                return {"matches": False, "reason": f"values differ in {column}"}
    return {"matches": True, "rows": len(left), "columns": len(left.columns)}


def _check_reference(root: Path, output: Path, profile: dict) -> dict:
    _verify_files(root, profile, "assertion_fixtures")
    checks = {}
    for relative in profile["assertion_fixtures"]:
        expected = _safe_file(root, relative)
        actual = output / expected.name
        if not actual.is_file():
            checks[expected.name] = {"matches": False, "reason": "calculated file missing"}
        else:
            checks[expected.name] = _compare_frames(actual, expected)
    return {"files": checks, "all_match": all(value["matches"] for value in checks.values())}


def _six(root: Path, output: Path, descriptor: dict, source_example: dict) -> tuple[dict, list]:
    from ..reproduction import _expectations

    response_codes = source_example["response_codes"]
    family_code = {"normal": "normal", "routine": "none", "mixed": "het", "precautionary": "uniform"}
    response_names = {"none": "routine", "het": "mixed", "uniform": "precautionary"}
    steps = np.arange(-12.0, 96.0, 0.5)
    hours = np.arange(0.0, 336.0, 0.5)
    od = {"steps": steps, "data": {}}
    aggregates, grid_frames, evidence = {}, {}, []
    for run_id, entry in descriptor["runs"].items():
        service_id = f"R__{'normal' if entry['family'] == 'normal' else 'd4_' + family_code[entry['family']]}__s{entry['seed']}"
        od["data"][service_id] = _service_object(root, run_id, entry, "D", 6, steps)
        aggregates[(family_code[entry["family"]], entry["seed"])] = _six_aggregate(_load_projection(root, entry), entry["clock_metadata"])
        replay = _safe_file(root, entry["grid_replay"])
        grid_frames[(family_code[entry["family"]], entry["seed"])] = pd.read_csv(replay, low_memory=False)
        evidence.append({"id": run_id, "seed": entry["seed"], "family": entry["family"],
                         "service_sums_sha256": _digest(_safe_file(root, entry["service_sums"])),
                         "selected_aggregates_sha256": _digest(_safe_file(root, entry["selected_aggregates"])),
                         "electrical_replay_sha256": _digest(replay),
                         "stage": "recorded service sums, selected aggregate projection and original isolated-area electrical replay"})
    d = {"C": {}}
    for response in response_codes:
        curves = [_six_uf(aggregates[(response, seed)], aggregates[("normal", seed)]) for seed in six_table.SEEDS]
        d["tu"] = curves[0][1]["t_uf"].astype(float) - 12.0
        d["C"][response] = {"uf_inc": np.array([[curve[district]["uf_inc"] for district in range(1, 7)] for curve in curves], float)}
    grid = {"h": hours, "data": {key: {} for key in ["normal", *response_codes]}}
    for family in grid["data"]:
        arrays = [six_grid.arr(grid_frames[(family, seed)], "ac_only", hours) for seed in six_table.SEEDS]
        grid["data"][family] = {metric: np.array([array[metric] for array in arrays]) for metric in ("nvd_delta", "tlr")}
    six_table.RESP, six_grid.RESP = list(response_codes), list(response_codes)
    series = six_table.six_series(d, od, grid)
    rows, metrics = [], {}
    for response in response_codes:
        name = response_names[response]
        for indicator in ("uf", "rel", "wt"):
            t, values, requests = series[indicator][response]
            locations = [(f"D{district}", district - 1) for district in (1, 2, 3, 5, 6)]
            primary = six_table.stats(t, values, locations, indicator, 79.0, False, requests)
            after = six_table.stats(np.asarray(t, float) - 31.0, values, locations, indicator, 48.0, False, requests)
            rows.append({"indicator": indicator, "response": name, "value": primary["v_peakmean"],
                         "clock": six_table.clock(60.0 + primary["t_peakmean"]), "location": primary["loc_peakmean"],
                         "after_value": after["v_peakmean"], "after_clock": six_table.clock(91.0 + after["t_peakmean"]),
                         "after_location": after["loc_peakmean"]})
            pd.DataFrame({"relative_interval_start_h": primary["tw"], "mean_worst_area_change": primary["mline"]}).to_csv(
                output / f"{name}_{indicator}_reported_mean_curve.csv", index=False)
    table_family = {"d4_none": "none", "d4_het": "het", "d4_uniform": "uniform", "normal": "normal"}
    get = lambda family, seed: grid_frames[(table_family[family], seed)]
    six_grid.ON, six_grid.WIN = 60.0, 79.0
    primary_grid = six_grid.table3(get, "ac_only", hours)
    six_grid.ON, six_grid.WIN = 91.0, 48.0
    after_grid = six_grid.table3(get, "ac_only", hours)
    six_grid.ON, six_grid.WIN = 60.0, 79.0
    for response in response_codes:
        for indicator in ("nvd", "tlr"):
            primary, after = primary_grid[indicator][response], after_grid[indicator][response]
            rows.append({"indicator": indicator, "response": response_names[response], "value": primary["value"],
                         "clock": primary["clock"], "location": primary["district"], "after_value": after["value"],
                         "after_clock": after["clock"], "after_location": after["district"]})
    for row in rows:
        decimals = source_example["reported_format_decimals"][row["indicator"]]
        row["formatted_value"] = six_table.fmt(row["value"], decimals, tex=False)
        row["formatted_after_value"] = six_table.fmt(row["after_value"], decimals, tex=False)
        metrics[f"{row['response']}.{row['indicator']}"] = row["value"]
        metrics[f"{row['response']}.{row['indicator']}.after"] = row["after_value"]
    pd.DataFrame(rows).to_csv(output / "reported_results.csv", index=False)
    checks = _expectations(metrics, source_example["expected_metrics"])
    return checks, evidence


def _berlin(root: Path, output: Path, descriptor: dict, source_example: dict) -> tuple[dict, list]:
    from ..reproduction import _expectations

    od = {"steps": BERLIN_STEPS, "data": {}}
    grid = {"h": BERLIN_H, "data": {key: {metric: [] for metric in ("nvd_delta", "tlr")} for key in ["normal", *BERLIN_RESP]}}
    aggregates, starts, evidence = {}, {}, []
    for run_id, entry in descriptor["runs"].items():
        od["data"][run_id] = _service_object(root, run_id, entry, "A", 58, BERLIN_STEPS)
        values, electrical, start = _berlin_aggregate(_load_projection(root, entry), entry["clock_metadata"])
        family = "normal" if entry["family"] == "normal" else entry["family"].replace("koep_", "")
        aggregates[(family, entry["seed"])] = values
        starts[(family, entry["seed"])] = start
        for metric in electrical:
            grid["data"][family][metric].append(electrical[metric])
        evidence.append({"id": run_id, "seed": entry["seed"], "family": entry["family"],
                         "service_sums_sha256": _digest(_safe_file(root, entry["service_sums"])),
                         "selected_aggregates_sha256": _digest(_safe_file(root, entry["selected_aggregates"])),
                         "stage": "recorded service sums and selected aggregate projection with original validity fields"})
    for family in grid["data"]:
        for metric in grid["data"][family]:
            grid["data"][family][metric] = np.array(grid["data"][family][metric])
    curves = {response: {seed: group_uf(aggregates[(response, seed)], aggregates[("normal", seed)], starts[(response, seed)], source_example["groups"])
                         for seed in BERLIN_SEEDS} for response in BERLIN_RESP}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        rows = table_rows(od, grid, curves, source_example["groups"]["ring"])
        write_curves(output, od, grid, curves, source_example["groups"])
    metrics = {}
    for row in rows:
        row["response"] = BERLIN_NAMES[row["resp"]]
        row["formatted_value"] = six_table.fmt(row["value"], source_example["reported_format_decimals"][row["ind"]], tex=False)
        metrics[f"{row['response']}.{row['ind']}"] = row["value"]
    pd.DataFrame(rows).to_csv(output / "reported_results.csv", index=False)
    checks = _expectations(metrics, source_example["expected_metrics"])
    return checks, evidence


def main(args, route: dict, source_example: dict) -> int:
    if not getattr(args, "recorded_measurement_root", None):
        raise ValueError("This route requires --recorded-measurement-root for its separately supplied measured stage.")
    if args.results_map or args.prepare_only or args.dataset_root or args.data_root or args.shared_dataset_root:
        raise ValueError("The recorded-measurement route is separate from native results maps, prepared inputs and simulation preparation.")
    if not args.output:
        raise ValueError("Supply a new --output directory for the recorded-measurement calculation.")
    root = Path(args.recorded_measurement_root).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if not root.is_dir():
        raise ValueError("The recorded-measurement root does not exist.")
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep analysis outputs separate from the software directory.")
    if output == root or output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError("Keep recorded measurements and calculated outputs in separate directories.")
    if output.exists():
        raise ValueError("Choose a new output directory; existing folders are never overwritten.")
    identities = json.loads(IDENTITY.read_text())
    profile_name = route["measurement_profile"]
    profile = identities["profiles"].get(profile_name)
    if not profile:
        raise ValueError("The selected recorded-measurement identity profile is not packaged.")
    checked = _verify_files(root, profile, "scientific_inputs")
    descriptor = _validate_descriptor(root, profile, source_example)
    output.mkdir(parents=True)
    _dump(output / "comparison_definition.json", {"route": route, "source_example": source_example})
    if profile["case"] == "six_district":
        checks, evidence = _six(root, output, descriptor, source_example)
    elif profile["case"] == "berlin":
        checks, evidence = _berlin(root, output, descriptor, source_example)
    else:
        raise ValueError("Unsupported recorded-measurement case.")
    metrics_pass = all(item["matches"] for item in checks.values())
    reference = None
    if getattr(args, "check_recorded_reference", False):
        reference = _check_reference(root, output, profile)
    passed = metrics_pass and (reference is None or reference["all_match"])
    _dump(output / "stage_evidence.json", evidence)
    if reference is not None:
        _dump(output / "reference_comparison.json", reference)
    report = {
        "example": args.example,
        "source_example": route["source_example"],
        "action": "calculate published statistics from a verified recorded-measurement stage",
        "measurement_profile": profile_name,
        "input_files_verified": len(checked),
        "runs": descriptor["run_count"],
        "checks": checks,
        "all_selected_metrics_match": metrics_pass,
        "reference_files": reference,
        "all_checks_pass": passed,
        "stage_boundary": "already measured service sums and selected interval/electrical arrays; no native event regeneration, vehicle simulation, charging replay or optimiser search",
        "native_raw_routes_unchanged": True,
        "scope": source_example["reference_scope"],
    }
    _dump(output / "comparison_report.json", report)
    print(json.dumps(report, indent=2))
    return 0 if passed else 1
