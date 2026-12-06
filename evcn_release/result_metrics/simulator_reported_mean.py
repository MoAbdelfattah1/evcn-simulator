"""Reproduce selected ten-seed Simulator response means using the original analysis.

Input binding, execution and receipts are portable wrappers. The numerical
series, envelope, averaging, peak and display functions retain the source rules.
"""
from __future__ import annotations

from argparse import Namespace
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import numpy as np
import pandas as pd
from . import simulator_mean_core as table
from . import simulator_grid_mean_core as grid
from . import simulator_uf_mean_core as uf
from .simulator_service import score_run
from ..network_rebuild import accept_built_network
from ..recording import csv_path, file_sha256, project


def start_settings_identity(value, path=()):
    """Exclude descriptive/output provenance, retaining the actual model flags.

    At the top level, the free text notes `scenario_notes` and the run label `mode` (`<scenario_id>_<days>d`, which the
    engine derives again from scenario_id) are not settings and are left out as well."""
    excluded = {"_engine_source_manifest", "_gf7_charging_provenance", "metadata", "results_dir",
                "run_provenance", "variant_provenance", "scenario_id"}
    if isinstance(value, dict):
        return {key: start_settings_identity(item, path + (key,)) for key, item in value.items()
                if key not in excluded and not key.endswith("_doc") and key != "note"
                and not (path == () and key in {"scenario_notes", "mode"})
                and not (path == ("_gf8_effective_rules",) and key in {"key", "scenario_blocks_merged"})}
    if isinstance(value, list):
        return [start_settings_identity(item, path) for item in value]
    return value


def _settings_sha(value):
    data = json.dumps(start_settings_identity(value), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def _check_configuration(raw, run):
    snapshot = raw / "config_snapshot.json"
    if not snapshot.is_file():
        raise ValueError(f"{run['id']}: missing completed-run config_snapshot.json")
    if file_sha256(snapshot) == run["historical_snapshot_sha256"]:
        return "exact retained configuration snapshot"
    start = raw / "input_config_at_start.json"
    if not start.is_file() or _settings_sha(json.loads(start.read_text())) != run["expected_start_settings_sha256"]:
        raise ValueError(f"{run['id']}: settings do not match the selected source, seed and case")
    return "matching effective model settings at execution start"


def _input_receipt(raw, run, expected_tree):
    receipt = raw.parent.parent / "input_manifest.json"
    if not receipt.is_file():
        return {"status": "historical run: no adjacent portable input receipt; supplied analysis files are hashed"}
    execution = raw.parent.parent / "execution_record.json"
    source_check = "no adjacent execution receipt"
    if execution.is_file():
        execution_data = json.loads(execution.read_text())
        actual = execution_data.get("runtime_reconstruction", {}).get("full_tree_sha256")
        if actual != expected_tree:
            raise ValueError(f"{run['id']}: physical implementation identity does not match this example")
        source_check = "matching preserved physical implementation"
    values = json.loads(receipt.read_text())
    hashes = {item.get("sha256") for item in values.values()}
    missing = [item["engine_path"] for item in run["expected_inputs"] if item["sha256"] not in hashes]
    if missing:
        raise ValueError(f"{run['id']}: input receipt does not contain the expected identities: {missing}")
    return {"status": "all selected input hashes verified", "receipt_sha256": file_sha256(receipt), "physical_source": source_check}


def _bind_records(raw, entry, output, station_table):
    records = Path(entry.get("records", raw / "derived_results")).expanduser().resolve()
    if not records.is_dir():
        if station_table is None:
            raise ValueError("Selected records are missing. Supply --dataset-root to derive them without changing the raw run.")
        records = output / "derived_records"
        project(raw, records, station_table)
        stage = "recording derived from raw events in this invocation"
    else:
        stage = "supplied selected recording stage"
    episodes = Path(entry["episodes"]).expanduser().resolve() if entry.get("episodes") else csv_path(records, "charging_episodes.csv")
    sources = {"charging_episodes.csv": episodes}
    for name in ["stranded_events.csv", "deferred_events.csv", "aggregated_metrics.csv"]:
        sources[name] = csv_path(records, name)
    view = output / "record_view"
    view.mkdir(parents=True)
    hashes = {}
    for name, source in sources.items():
        if not source.is_file():
            raise ValueError(f"Missing selected analysis input: {source}")
        destination = view / (name + ".gz" if source.suffix == ".gz" else name)
        try:
            destination.symlink_to(source)
        except OSError:
            shutil.copy2(source, destination)
        hashes[name] = {"source": str(source), "sha256": file_sha256(source)}
    _dump(view / "BOUND_INPUTS.json", hashes)
    return view, {"status": stage, "files": hashes}


def _replay(raw, runtime, output, max_seconds):
    command = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "grid_replay_worker.py"),
               str(raw), str(runtime), "p1", str(output)]
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1", MPLCONFIGDIR=str(output / "cache/matplotlib"),
               NUMBA_CACHE_DIR=str(output / "cache/numba"))
    with (output.parent / (output.name + ".log")).open("w") as log:
        result = subprocess.run(command, cwd=runtime, env=env, stdout=log, stderr=subprocess.STDOUT,
                                timeout=max_seconds, check=False)
    if result.returncode:
        raise ValueError(f"Electrical replay failed for {raw}: return code {result.returncode}")
    return output / raw.name / "district_steps.csv.gz"


def _validate_replay(path, raw):
    gate = path.parent / "gate.json"
    if not gate.is_file():
        raise ValueError(f"A selected isolated-area replay needs its gate.json identity: {path}")
    data = json.loads(gate.read_text())
    scenario = json.loads((raw / "config_snapshot.json").read_text()).get("scenario_id")
    if data.get("run") not in {raw.name, scenario}:
        raise ValueError("The electrical replay identity does not match its mapped raw run.")
    if data.get("mode") != "p1" or data.get("replay_power") != {"district_disconnection_mode": "remove_bus", "dispatch_basis": "total_load"}:
        raise ValueError("The electrical rows require isolated-area/total-load replay, not recorded grid values.")
    return {"district_steps_sha256": file_sha256(path), "gate_sha256": file_sha256(gate),
            "stage": "separately supplied isolated-area electrical replay", "settings": data["replay_power"]}


def main(args, example):
    from ..cli import select, prepare_workspace, execute, sha256
    from ..input_layout import InputLayout
    from ..reproduction import _resource, _expectations, _selected_result_directory

    if getattr(args, "write_results_map_template", None):
        target = Path(args.write_results_map_template).expanduser().resolve()
        if target.exists():
            raise ValueError("Refusing to overwrite an existing results-map file.")
        template = _resource(example["results_map_template"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, target)
        print(f"Wrote {len(example['runs'])}-run results-map template: {target}")
        return 0

    if not args.output:
        raise ValueError("Supply a new --output directory for the reported comparison.")
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep analysis outputs separate from the software directory.")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty comparison directory.")
    supplied = json.loads(Path(args.results_map).expanduser().read_text()) if args.results_map else None
    ids = {run["id"] for run in example["runs"]}
    if supplied is not None and (not isinstance(supplied, dict) or set(supplied) != ids):
        raise ValueError(f"This reported comparison requires exactly these run IDs: {sorted(ids)}")
    if args.prepare_only and supplied is not None:
        raise ValueError("Choose --prepare-only or --results-map.")
    response_codes = example["response_codes"]
    response_names = {"none": "routine", "het": "mixed", "uniform": "precautionary"}
    family_codes = {"normal": "normal", **{response_names[c]: c for c in response_codes}}
    plans = []
    for run in example["runs"]:
        source = _resource(run["configuration"])
        if sha256(source) != run["configuration_sha256"]:
            raise ValueError(f"Packaged configuration hash mismatch: {run['id']}")
        command = Namespace(command="run", configuration=str(source), execution_setup=run["execution_setup"],
                            method=None, profile=None, override=None, model_options=None, seed=None, sample=None,
                            days=None, warmup_days=None, recording_policy="station-attempts", dataset_root=args.dataset_root,
                            data_root=args.data_root, shared_dataset_root=args.shared_dataset_root,
                            output=str(output / "runs" / run["id"]), max_seconds=args.max_seconds)
        profile, configuration, _ = select(command)
        layout = InputLayout(command, profile)
        station = layout.resolve(configuration["network"]["cache_dir"] + "/district_stations.csv") if layout.roots else None
        station = station[0] if station else None
        entry = supplied[run["id"]] if supplied is not None else None
        if isinstance(entry, str):
            entry = {"raw": entry}
        if entry is not None:
            if not isinstance(entry, dict) or "raw" not in entry:
                raise ValueError("Each result-map entry needs a raw directory and optional records, episodes, grid_replay and runtime paths.")
            raw = Path(entry["raw"]).expanduser().resolve()
            for name in ["raw", "records", "episodes", "grid_replay", "runtime"]:
                if entry.get(name):
                    value = Path(entry[name]).expanduser().resolve()
                    if output == value or output.is_relative_to(value) or value.is_relative_to(output):
                        raise ValueError("Keep the new analysis output separate from every supplied input path.")
            _check_configuration(raw, run)
        else:
            for item in run["expected_inputs"]:
                resolved = layout.resolve(item["engine_path"])
                if not resolved or not resolved[0].is_file() or sha256(resolved[0]) != item["sha256"]:
                    if accept_built_network(item, layout, command, profile, configuration):
                        continue
                    raise ValueError(f"{run['id']}: expected input identity does not match {item['engine_path']}")
        plans.append((run, source, command, profile, configuration, entry, station))
    output.mkdir(parents=True, exist_ok=True)
    _dump(output / "comparison_definition.json", example)
    bound, evidence = {}, []
    H, steps = np.arange(0.0, 336.0, 0.5), np.arange(-12.0, 96.0, 0.5)
    OD = {"steps": steps, "data": {}}
    G = {"h": H, "data": {key: {} for key in ["normal", *response_codes]}}
    grid_frames = {}
    for run, source, command, profile, configuration, entry, station in plans:
        prepared = None
        if entry is None:
            prepared = prepare_workspace(command, profile, configuration, source)
            if args.prepare_only:
                continue
            code = execute(command, prepared)
            if code:
                raise ValueError(f"Run {run['id']} did not finish successfully: {code}")
            raw = _selected_result_directory(prepared.parent / "results", configuration)
            entry = {"raw": str(raw), "runtime": str(prepared)}
        raw = Path(entry["raw"]).expanduser().resolve()
        case = output / "analysis" / run["id"]
        case.mkdir(parents=True)
        view, record_stage = _bind_records(raw, entry, case, station)
        replay = Path(entry["grid_replay"]).expanduser().resolve() if entry.get("grid_replay") else None
        replay_recalculated = replay is None
        if replay is None:
            runtime = Path(entry["runtime"]).expanduser().resolve() if entry.get("runtime") else raw.parent.parent / "runtime"
            if not (runtime / "src/evcn").is_dir():
                replay_command = copy.copy(command)
                replay_command.output = str(output / "replay_workspaces" / run["id"])
                runtime = prepare_workspace(replay_command, profile, configuration, source)
            replay = _replay(raw, runtime, case / "isolated_grid", args.max_seconds)
        grid_stage = _validate_replay(replay, raw)
        if replay_recalculated:
            grid_stage["stage"] = "isolated-area electrical replay recalculated in this invocation"
        original_id = f"R__{'normal' if run['family'] == 'normal' else 'd4_' + family_codes[run['family']]}__s{run['seed']}"
        bound[original_id] = {"raw": str(raw), "records": str(view)}
        res, info = score_run(raw, view, {d: [d] for d in range(1, 7)}, steps, 60.0)
        OD["data"][original_id] = {"res": res, "info": info}
        np.savez_compressed(case / "service_sums.npz", steps=steps,
                            **{f"D{d}_{k}": v for d, values in res.items() for k, v in values.items()})
        frame = pd.read_csv(replay)
        grid_frames[(run["family"], run["seed"])] = frame
        evidence.append({"id": run["id"], "seed": run["seed"], "configuration": _check_configuration(raw, run),
                         "input_identity": _input_receipt(raw, run, example["model_implementation_sha256"]), "recording_stage": record_stage,
                         "service_stage": "recalculated from raw charging events and supplied/derived selected records",
                         "raw_charging_events_sha256": file_sha256(csv_path(raw, "charging_events.csv")),
                         "electrical_stage": grid_stage})
        _dump(output / "stage_evidence.json", evidence)
        print(f"Analysed {run['id']}", flush=True)
    if args.prepare_only:
        _dump(output / "comparison_status.json", {"status": f"prepared {len(example['runs'])} runs; no simulation or numerical reproduction claimed"})
        print(f"Prepared {len(example['runs'])} runs without simulating: {output}")
        return 0
    uf.bind(bound)
    D = {"C": {}}
    for response in response_codes:
        curves = [uf.curves(f"R__d4_{response}__s{s}", f"R__normal__s{s}") for s in table.SEEDS]
        D["tu"] = curves[0]["districts"][1]["t_uf"].astype(float) - 12.0
        D["C"][response] = {"uf_inc": np.array([[c["districts"][d]["uf_inc"] for d in range(1, 7)] for c in curves], float)}
    for family, key in family_codes.items():
        arrays = [grid.arr(grid_frames[(family, seed)], "ac_only", H) for seed in table.SEEDS]
        G["data"][key] = {metric: np.array([a[metric] for a in arrays]) for metric in ["nvd_delta", "tlr"]}
    table.RESP, grid.RESP = list(response_codes), list(response_codes)
    series = table.six_series(D, OD, G)
    rows, metrics = [], {}
    for response in response_codes:
        name = response_names[response]
        for indicator in ["uf", "rel", "wt"]:
            t, X, N = series[indicator][response]
            locs = [(f"D{d}", d - 1) for d in [1, 2, 3, 5, 6]]
            value = table.stats(t, X, locs, indicator, 79.0, False, N)
            after = table.stats(np.asarray(t, float) - 31.0, X, locs, indicator, 48.0, False, N)
            rows.append({"indicator": indicator, "response": name, "value": value["v_peakmean"],
                         "clock": table.clock(60.0 + value["t_peakmean"]), "location": value["loc_peakmean"],
                         "after_value": after["v_peakmean"], "after_clock": table.clock(91.0 + after["t_peakmean"]),
                         "after_location": after["loc_peakmean"]})
            filename = f"{indicator}_reported_mean_curve.csv" if len(response_codes) == 1 else f"{name}_{indicator}_reported_mean_curve.csv"
            pd.DataFrame({"relative_interval_start_h": value["tw"], "mean_worst_area_change": value["mline"]}).to_csv(output / filename, index=False)
    code_families = {"normal": "normal", **{f"d4_{code}": response_names[code] for code in response_codes}}
    get = lambda family, seed: grid_frames[(code_families[family], seed)]
    grid.ON, grid.WIN = 60.0, 79.0
    values = grid.table3(get, "ac_only", H)
    grid.ON, grid.WIN = 91.0, 48.0
    after = grid.table3(get, "ac_only", H)
    grid.ON, grid.WIN = 60.0, 79.0
    for response in response_codes:
        for indicator in ["nvd", "tlr"]:
            value, post = values[indicator][response], after[indicator][response]
            rows.append({"indicator": indicator, "response": response_names[response], "value": value["value"], "clock": value["clock"],
                         "location": value["district"], "after_value": post["value"], "after_clock": post["clock"],
                         "after_location": post["district"]})
    for row in rows:
        decimals = example["reported_format_decimals"][row["indicator"]]
        row["formatted_value"] = table.fmt(row["value"], decimals, tex=False)
        row["formatted_after_value"] = table.fmt(row["after_value"], decimals, tex=False)
        metrics[f"{row['response']}.{row['indicator']}"] = row["value"]
        metrics[f"{row['response']}.{row['indicator']}.after"] = row["after_value"]
    pd.DataFrame(rows).to_csv(output / "reported_results.csv", index=False)
    checks = _expectations(metrics, example["expected_metrics"])
    passed = all(x["matches"] for x in checks.values())
    report = {"example": args.example, "reference_scope": example["reference_scope"], "action": "analyse supplied results" if supplied else "new simulations and original analysis",
              "runs": len(example["runs"]), "responses": [response_names[c] for c in response_codes], "seeds": example["seed_list"], "vehicles": 35000, "charging_points": 1600,
              "normal_reference": "same-seed normal; original day-type/time-bin profile for UF",
              "statistic": "peak of the ten-seed mean of each seed's worst powered district at each step",
              "powered_districts": [1, 2, 3, 5, 6], "outage_onset_absolute_h": 60.0,
              "interval_start_window_h": [0.0, 79.0], "post_restoration_interval_start_window_h": [31.0, 79.0],
              "checks": checks, "all_selected_metrics_match": passed, "stage_evidence": "stage_evidence.json",
              "source_provenance": example["source_provenance"],
              "scope": example["reference_scope"]}
    _dump(output / "comparison_report.json", report)
    print(json.dumps(report, indent=2))
    return 0 if passed else 1
