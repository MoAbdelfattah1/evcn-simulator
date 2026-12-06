"""Recalculate a selected Operational Response table from original measurements.

The input stage contains per-condition measurements, rather than the final table
means. Original half-hour, location-selection, dash, seed-mean and display rules
are kept below; portable input binding and output receipts surround those rules.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
from threading import Lock
from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy import stats as SST

SEEDS = [42, 100042, 200042, 300042, 400042]
LOC = {"d3": "D3", "d4": "D4", "d5": "D5", "d6": "D6", "d4d6": "D4+D6", "d3d4d5": "D3+D4+D5"}
ND = {"ufi": 0, "ufr": 1, "rconn": 2, "wt": 0}
THR = {"ufi": 10.0, "ufr": 2.0, "rconn": 0.01, "wt": 2.0}
MINUS_TEX = "$-$"
ES = {}
_LOCK = Lock()
_RESOURCE_ROOT = Path(__file__).resolve().parents[1] / "resources" / "operational_reported_mean"

def half_up(v: float, nd: int) -> float:
    q = Decimal(1).scaleb(-nd)
    r = float(Decimal(repr(float(v))).quantize(q, rounding=ROUND_HALF_UP))
    return 0.0 if r == 0 else r

def r05(v: float) -> float:
    return float((Decimal(repr(float(v))) * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP)) / 2

def fmt_tex(mk: str, v: float, plus=True) -> str:
    """'+613', '$-$45', '0.00' (the T1 format)."""
    nd = ND[mk]
    v = round(v, nd)
    if v == 0:
        return f"{0:.{nd}f}"
    return ("+" if v > 0 else MINUS_TEX) + f"{abs(v):,.{nd}f}"

def worse(mk, e):
    return e < -THR[mk] - 1e-9 if mk == "rconn" else e > THR[mk] + 1e-9

def better(mk, e):
    return e > THR[mk] + 1e-9 if mk == "rconn" else e < -THR[mk] - 1e-9

def pcell(s, mk, st, du, lv):
    """Table 2 cell of seed s (pc_options_all + threshold dash), 'NR' when not run."""
    e = ES[s].get((mk, st, du, lv))
    if e is None:
        return "NR"
    old = dict(A_PC.THR); A_PC.THR["ufr"] = 2.0
    try:
        ch = A_PC.worse(mk, e) | A_PC.better(mk, e)
    finally:
        A_PC.THR.update(old)
    if not ch.any():
        return None
    raw = float(e[ch].mean())
    v = A_PC.p.half_up(raw, ND[mk])
    return None if v == 0 or abs(v) <= THR[mk] + 1e-12 else raw

def tfac(n):
    return float(SST.t.ppf(0.975, n - 1) / np.sqrt(n)) if n > 1 else np.nan

def t2_seed(est, s, mk, st, du, lv):
    if est == "b2h":
        x = S.pcell(s, mk, st, du, lv)
        return None if x == "NR" else (0.0 if x is None else float(x))
    e = S.ES[s].get((mk, st, du, lv))
    return None if e is None else float(np.mean(e))

def summ(vals, spread):
    """mean, half length of the bar (one SD or the half width of the 95% CI), n"""
    x = np.array([v for v in vals if v is not None], float)
    n = len(x)
    m = float(x.mean())
    sd = float(x.std(ddof=1)) if n > 1 else np.nan
    return m, (sd if spread == "sd" else sd * tfac(n)), n

def is_dash(mk, v):
    return v is None or (isinstance(v, float) and not np.isfinite(v)) or abs(B.half_up(v, ND[mk])) <= THR[mk] + 1e-12

def pfmt(mk, v):
    return A_PC.p.fmt_tex(mk, A_PC.p.half_up(v, ND[mk]))

# The original calculation modules shared these numerical helpers. These small
# namespaces keep their preserved function bodies separate from file handling.
A_PC = SimpleNamespace(THR=THR, worse=worse, better=better,
                       p=SimpleNamespace(half_up=half_up, r05=r05, fmt_tex=fmt_tex))
B = SimpleNamespace(half_up=half_up)
S = SimpleNamespace(pcell=pcell, ES=ES)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _bool_values(series, expected, name):
    if not series.astype(str).str.lower().eq(str(expected).lower()).all():
        raise ValueError(f"The selected measurements failed {name}.")


def _read_changes(stage):
    """Pair the six locations without changing their original units or precision."""
    stage = Path(stage)
    own = pd.read_csv(stage / "own_normal_four_seeds_24h_60_100.csv")
    first = pd.read_csv(stage / "seed42_paired_measurements_24h_60.csv")
    if len(own) != 96 or len(first) != 48:
        raise ValueError("This table needs all 96 later-seed rows and 48 seed-42 paired measurement rows.")
    keys = ["seed", "location", "duration_h", "control_mode", "cap"]
    if own.duplicated(keys).any():
        raise ValueError("Duplicate per-condition measurements would change the reported ensemble.")
    _bool_values(own.gate_ok, True, "the original run gates")
    _bool_values(own.outage_enabled, True, "the outage selection")
    if not own.error.fillna("").eq("").all():
        raise ValueError("The input stage contains an original measurement error.")
    if set(own.seed) != set(SEEDS[1:]) or not own.duration_h.eq(24).all():
        raise ValueError("The selected table requires the four recorded later seeds and a 24-hour outage.")
    if first.duplicated(["metric", "control_setting", "location"]).any():
        raise ValueError("Duplicate seed-42 paired measurements would change the reported ensemble.")
    if not first.duration_h.eq(24).all() or not first.partial_charging_percent.eq(60).all():
        raise ValueError("The seed-42 stage must contain the selected 60-percent / 24-hour comparison.")
    changes, censoring = {}, []
    for seed in SEEDS[1:]:
        q = own[own.seed == seed].copy()
        q["ufr_v"] = [float(r.ufr) if r.ufr == r.ufr else float(r.sim_days) * 24.0 - 60.0 - float(r.duration_h)
                        for r in q.itertuples()]
        for r in q.itertuples():
            if r.ufr != r.ufr:
                censoring.append({"case_id": r.case_id, "seed": seed, "recovery_h": r.ufr_v,
                                  "rule": "simulation_days * 24 - 60 - outage_duration_h"})
        changes[seed] = {}
        for mode, setting in [("both", "on"), ("none", "off")]:
            full = q[(q.control_mode == mode) & (q.cap == 100)].set_index("location").reindex(list(LOC))
            part = q[(q.control_mode == mode) & (q.cap == 60)].set_index("location").reindex(list(LOC))
            if len(full) != 6 or len(part) != 6 or full.ufi.isna().any() or part.ufi.isna().any():
                raise ValueError(f"Seed {seed}, controls {setting}: incomplete six-location pairing.")
            for metric in ["ufi", "rconn", "wt"]:
                changes[seed][(metric, setting, 24, 60)] = (part[metric] - full[metric]).to_numpy(float)
            changes[seed][("ufr", setting, 24, 60)] = np.array([r05(x) - r05(y) for x, y in zip(part.ufr_v, full.ufr_v)])
    changes[42] = {}
    for metric, stored_name in [("ufi", "utilisation"), ("rconn", "reliability"), ("wt", "waiting"), ("ufr", "recovery")]:
        for setting, stored_setting in [("on", "both"), ("off", "neither")]:
            q = first[(first.metric == stored_name) & (first.control_setting == stored_setting)].set_index("location").reindex(list(LOC))
            if len(q) != 6 or q.partial_outcome.isna().any() or q.same_setting_100_percent_outcome.isna().any():
                raise ValueError(f"Seed 42, {metric}, controls {setting}: incomplete paired measurement stage.")
            if metric == "ufr":
                values = np.array([r05(x) - r05(y) for x, y in zip(q.partial_outcome, q.same_setting_100_percent_outcome)])
            elif metric == "rconn":
                # This source records a positive loss in percentage points.
                # Preserve subtraction before division, as in its original chain.
                values = -(q.partial_outcome - q.same_setting_100_percent_outcome).values / 100.0
            else:
                values = (q.partial_outcome - q.same_setting_100_percent_outcome).values.astype(float)
            changes[42][(metric, setting, 24, 60)] = values
    if any(not np.isfinite(values).all() for items in changes.values() for values in items.values()):
        raise ValueError("The selected per-location changes must all be finite.")
    return changes, censoring


def calculate(stage):
    """Return the eight cells from measurements; no expected values enter here."""
    changes, censoring = _read_changes(stage)
    cells, locations = [], []
    # Original functions share a read-only array map and a temporary threshold.
    # Serialize this short calculation so separate callers cannot mix ensembles.
    global ES
    with _LOCK:
        previous = ES
        ES = changes
        S.ES = changes
        try:
            for metric in ["ufi", "rconn", "wt", "ufr"]:
                for setting in ["on", "off"]:
                    seed_values, counts, seed_dashes = [], [], []
                    for seed in SEEDS:
                        e = changes[seed][(metric, setting, 24, 60)]
                        selected = worse(metric, e) | better(metric, e)
                        value = t2_seed("b2h", seed, metric, setting, 24, 60)
                        if value is None:
                            raise ValueError("A five-seed printed cell cannot be replaced by a smaller available-seed mean.")
                        seed_values.append(value)
                        counts.append(int(selected.sum()))
                        seed_dashes.append(pcell(seed, metric, setting, 24, 60) is None)
                        for location, delta, chosen in zip(LOC.values(), e, selected):
                            locations.append({"metric": metric, "controls": setting, "seed": seed,
                                              "location": location, "paired_change": float(delta),
                                              "selected_by_original_rule": bool(chosen)})
                    mean, sd, n = summ(seed_values, "sd")
                    displayed = "--" if is_dash(metric, mean) else pfmt(metric, mean)
                    cells.append({"metric": metric, "controls": setting, "seed_order": list(SEEDS),
                                  "seed_values": seed_values, "selected_location_counts": counts,
                                  "seed_dash_counted_as_zero": seed_dashes, "mean": mean,
                                  "sample_standard_deviation": sd, "n_seeds": n,
                                  "table_cell_tex": displayed,
                                  "table_cell": displayed.replace("$-$", "−")})
        finally:
            ES = previous
            S.ES = previous
    return {"scope": "Original per-condition measurements to selected Table 3 cells; no simulation or raw-event remeasurement",
            "duration_h": 24, "partial_limit_percent": 60, "reference_limit_percent": 100,
            "seeds": list(SEEDS), "outage_locations": list(LOC.values()), "cells": cells,
            "location_changes": locations, "censored_recovery_inputs": censoring}


def check_reference(result, expected_file):
    """Check already calculated results against the separately stored assertions."""
    expected = json.loads(Path(expected_file).read_text())
    actual = {(c["metric"], c["controls"]): c for c in result["cells"]}
    checks = []
    for target in expected["cells"]:
        item = actual[(target["metric"], target["controls"])]
        checks.append({"metric": target["metric"], "controls": target["controls"],
                       "seed_values_exact": item["seed_values"] == target["seed_values"],
                       "mean_exact": item["mean"] == target["mean"],
                       "display_exact": item["table_cell_tex"] == target["table_cell_tex"],
                       "selected_location_counts_exact": item["selected_location_counts"] == target["selected_location_counts"]})
    return {"checks": checks, "all_exact": all(all(v for k, v in c.items() if k not in {"metric", "controls"}) for c in checks)}


def _stage_receipt(stage, manifest):
    files = []
    for item in manifest["measurement_inputs"]:
        source = stage / item["file"]
        if not source.is_file() or _sha(source) != item["sha256"]:
            raise ValueError(f"The selected original measurement input failed its identity check: {item['file']}")
        files.append({"file": item["file"], "sha256": item["sha256"], "rows": item["rows"]})
    return {"stage": manifest["stage"], "files": files}


def _write_csv(path, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(args, example):
    """Run the selected observation-to-table calculation through the public CLI."""
    if getattr(args, "write_results_map_template", None):
        target = Path(args.write_results_map_template).expanduser().resolve()
        if target.exists():
            raise ValueError("Refusing to overwrite an existing results map.")
        target.parent.mkdir(parents=True, exist_ok=True)
        _dump(target, {"observation_stage": "/path/to/original_measurement_inputs"})
        print(f"Wrote measurement-stage results-map template: {target}")
        return 0
    if not getattr(args, "output", None):
        raise ValueError("Supply a new --output directory for the reported comparison.")
    if getattr(args, "prepare_only", False) and getattr(args, "results_map", None):
        raise ValueError("Choose --prepare-only or --results-map.")
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep analysis outputs separate from the software directory.")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty comparison directory.")
    stage = _RESOURCE_ROOT
    if getattr(args, "results_map", None):
        mapping = json.loads(Path(args.results_map).expanduser().read_text())
        if not isinstance(mapping, dict) or set(mapping) != {"observation_stage"}:
            raise ValueError("This results map needs exactly an observation_stage directory, not individual raw-run paths.")
        stage = Path(mapping["observation_stage"]).expanduser().resolve()
    if output == stage or output.is_relative_to(stage) or stage.is_relative_to(output):
        raise ValueError("Keep the new output separate from the supplied measurement stage.")
    manifest = json.loads((_RESOURCE_ROOT / "measurement_manifest.json").read_text())
    receipt = _stage_receipt(stage, manifest)
    output.mkdir(parents=True, exist_ok=True)
    _dump(output / "input_receipt.json", receipt)
    _dump(output / "comparison_definition.json", example)
    if getattr(args, "prepare_only", False):
        destination = output / "analysis_inputs"
        destination.mkdir()
        for item in manifest["measurement_inputs"]:
            shutil.copyfile(stage / item["file"], destination / item["file"])
        shutil.copyfile(_RESOURCE_ROOT / "measurement_manifest.json", destination / "measurement_manifest.json")
        _dump(output / "analysis_plan.json", {"stage": manifest["stage"], "seeds": SEEDS,
              "locations": list(LOC.values()), "prepares_complete_fleet_ensemble": False,
              "fresh_fleet_execution_supported_by_this_command": False,
              "note": "Prepared the original measurement inputs only. This command does not prepare or launch the 120 contributing outage runs or their normal references."})
        _dump(output / "comparison_status.json", {"status": "prepared original measurement-stage inputs; no numerical reproduction claimed"})
        print(f"Prepared original measurement-stage inputs without simulating: {output}")
        return 0
    # All numbers are calculated and written before reading the reference assertions.
    result = calculate(stage)
    _dump(output / "operational_reported_mean.json", result)
    _write_csv(output / "location_changes.csv", result["location_changes"])
    _write_csv(output / "reported_cells.csv", [{k: v for k, v in cell.items() if k not in {"seed_values", "seed_order", "selected_location_counts", "seed_dash_counted_as_zero"}} for cell in result["cells"]])
    _write_csv(output / "seed_cells.csv", [{"metric": cell["metric"], "controls": cell["controls"], "seed": seed,
               "value_entering_seed_mean": value, "selected_location_count": count,
               "dash_counted_as_zero": dash} for cell in result["cells"]
               for seed, value, count, dash in zip(SEEDS, cell["seed_values"], cell["selected_location_counts"], cell["seed_dash_counted_as_zero"])])
    checks = check_reference(result, _RESOURCE_ROOT / "reference_assertions.json")
    _dump(output / "reference_checks.json", checks)
    status = {"status": "exact selected reported aggregate" if checks["all_exact"] else "selected aggregate differs from reference",
              "all_exact": checks["all_exact"], "calculation_stage": manifest["stage"],
              "fresh_fleet_runs": 0, "raw_events_remeasured": False, "cells_checked": len(checks["checks"])}
    _dump(output / "comparison_status.json", status)
    print(f"Calculated eight reported cells from all five original seeds; exact checks: {checks['all_exact']}: {output}")
    return 0 if checks["all_exact"] else 1
