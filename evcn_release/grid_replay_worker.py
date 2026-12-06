"""Replay completed interval loads through the preserved electrical implementation.

The isolated-area mode disconnects represented buses and incident components,
uses total-load dispatch and disables emergency voltage-collapse shedding. It is
an additional electrical calculation, not an unchanged raw engine trajectory.
No vehicle, charging or behavioural state is rerun.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

RUN_DIR, RUNTIME, MODE, OUT_DIR = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
VERSION = "gf34"
assert MODE in ("orig", "p1")
SRC = RUNTIME / "src"
sys.path.insert(0, str(SRC))
sys.dont_write_bytecode = True

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import evcn  # noqa: E402
assert Path(evcn.__file__).resolve().is_relative_to(SRC.resolve()), evcn.__file__
from evcn.config import project_root, resolve_path  # noqa: E402
from evcn.network.operations import LoadSheddingState  # noqa: E402
from evcn.network.relay_state import RelayState  # noqa: E402
from evcn.simulation import master as M  # noqa: E402
from evcn.simulation.interval_causal_grid import IntervalCausalGrid  # noqa: E402
from evcn.simulation.outage import outage_districts_at  # noqa: E402

t0 = time.time()
run = RUN_DIR.name
OUT = OUT_DIR / run
if OUT.exists() and any(OUT.iterdir()):
    raise ValueError("Refusing to overwrite existing electrical replay outputs.")
OUT.mkdir(parents=True, exist_ok=True)

cfg = json.loads((RUN_DIR / "config_snapshot.json").read_text())
if cfg.get("case_study") == "berlin" or (cfg.get("network") or {}).get("source") == "berlin":
    raise ValueError("This supplied replay supports the six-district electrical case; Berlin retains its recorded grid outputs.")
inp = json.loads((RUN_DIR / "input_config_at_start.json").read_text())
for k in ("power", "grid_reactive", "outage", "simulation"):
    a, b = cfg.get(k), inp.get(k)
    if k == "simulation":
        a = {x: y for x, y in a.items() if x != "processes"}; b = {x: y for x, y in b.items() if x != "processes"}
    assert a == b, f"config_snapshot and input_config_at_start differ in {k}"
if VERSION == "gf34":
    cfg["_gf7_legacy"] = inp.get("_gf7_legacy", cfg.get("_gf7_legacy", {}))
    from evcn.simulation import gridfix7 as _gf7  # noqa: E402
    M._PF_CATCH_ALL[0] = _gf7.legacy(cfg, "power_flow_catch_all")
    solve = M._run_power_flow_no_voltage_without_ac      # the solver the chronological path is given (master.py:609)
else:
    solve = M._run_power_flow_with_fallback              # dev44 master.py:552

orig_power = {k: cfg["power"].get(k) for k in ("district_disconnection_mode", "dispatch_basis")}
gr = cfg.get("grid_reactive", {})
assert not gr.get("relay_trip_enabled") and not gr.get("load_shedding_enabled"), "relays or shedding on"
assert not gr.get("undervoltage_load_shedding_enabled", False), "undervoltage shedding on"
assert not gr.get("relay_trip_transformers_enabled", False)
assert str(gr.get("emergency_shed_mode", "district")) == "district"
assert cfg["simulation"]["execution_mode"] == "chronological" and cfg["simulation"]["grid_coupling"] == "interval_average"
if MODE == "p1":
    cfg["power"]["district_disconnection_mode"] = "remove_bus"
    cfg["power"]["dispatch_basis"] = "total_load"

tsm = int(cfg["simulation"]["time_step_minutes"])
profile = pd.read_csv(resolve_path(cfg["power"]["base_load_profile_source"], project_root()), comment="#")
slack_cap = sum(float(g["p_mw"]) for g in cfg["power"]["generators"] if g.get("is_slack", False))
cfg["_relay_state"] = RelayState(config=gr, time_step_minutes=tsm)
cfg["_shed_state"] = LoadSheddingState(config=gr, slack_capacity_mw=float(slack_cap or 40.0), time_step_minutes=tsm)
power_load_weight = 1.0  # scale_sample_to_population false in every run -> population_weight 1.0 (master.py)
assert not cfg.get("scale_sample_to_population", False)
grid = IntervalCausalGrid(cfg, profile, solve, power_load_weight=power_load_weight)
assert grid.case.disconnection_mode == cfg["power"]["district_disconnection_mode"]
assert grid.case.dispatch_basis == cfg["power"]["dispatch_basis"]

LN = [l["name"] for l in cfg["power"]["lines"]]
D = grid.case.districts
rows = [json.loads(x) for x in (RUN_DIR / "grid_interval_observations.jsonl").read_text().splitlines() if x.strip()]

iv, maxd = [], {"vm": 0.0, "base_vm": 0.0, "line": 0.0, "base_load": 0.0}
outside = {"vm": 0.0, "base_vm": 0.0, "line": 0.0}
solver_mismatch, sched_mismatch = [], []
stored_snaps = []
for row in rows:
    s, e = float(row["absolute_start_h"]), float(row["absolute_end_h"])
    day, hour = grid._calendar(s)
    sched = set(int(x) for x in outage_districts_at(day, hour, cfg.get("outage", {})))
    stored_blocked = set(int(x) for x in row["blocked_districts"])
    if sched != stored_blocked:
        sched_mismatch.append((s, sorted(sched), sorted(stored_blocked)))
    grid.scheduled = set(stored_blocked)          # the run's own topology (no relays/shedding: blocked == scheduled)
    grid._publish()
    loads = {int(k): float(v) for k, v in row["district_ev_load_mw"].items()}
    net, base, ev = grid._net(s, loads)
    if VERSION == "gf34":
        assert net.get("_evcn_islands") == [], f"island at {s}: {net.get('_evcn_islands')}"
        vm, line, mode = grid._solve(net) if MODE == "orig" else grid._solve(net, emergency=False)
        assert not net.get("_evcn_collapse_extra"), "collapse shedding reached"
    else:
        vm, line, mode = grid.solve(net)
    grid.solver_calls += 1
    snap = grid._snapshot(net, base, ev, vm, line, mode, s)
    grid.intervals.append((s, e, snap))
    # stored values as a snapshot (for the full precision NVD/TLR check through the same day_frames code)
    st = copy.deepcopy(snap)
    st.update(vm=list(row["vm_pu"]), base_vm=list(row["base_vm_pu"]), line=list(row["line_loading_percent"]),
              mode=row["solver"])
    stored_snaps.append((s, e, st))
    # comparisons with the stored interval values
    is_out = bool(stored_blocked)
    for key, sk in (("vm", "vm_pu"), ("base_vm", "base_vm_pu"), ("line", "line_loading_percent")):
        a = np.asarray(snap[key], float); b = np.asarray(row[sk], float)
        d = float(np.nanmax(np.abs(a - b))) if len(a) == len(b) else float("inf")
        if np.isnan(a).any() or np.isnan(b).any():
            d = max(d, 0.0 if np.array_equal(np.isnan(a), np.isnan(b)) else float("inf"))
        maxd[key] = max(maxd[key], d)
        if not is_out:
            outside[key] = max(outside[key], d)
    for d_ in D:
        if d_ not in stored_blocked:
            maxd["base_load"] = max(maxd["base_load"], abs(float(base[d_]) - float(row["district_base_load_mw"][str(d_)])))
    if mode != row["solver"]:
        solver_mismatch.append((s, mode, row["solver"]))
    # generation vs demand and topology
    gen_set = float(net.gen.p_mw[net.gen.in_service].sum()) if len(net.gen) else 0.0
    res_gen = float(net.res_gen.p_mw.sum()) if hasattr(net, "res_gen") and len(net.res_gen) else float("nan")
    slack = float(net.res_ext_grid.p_mw.sum()) if hasattr(net, "res_ext_grid") and len(net.res_ext_grid) else float("nan")
    dem = float(net.load.p_mw[net.load.in_service].sum())
    off = set(grid.scheduled)
    rec = dict(start_h=s, end_h=e, day=day, time_bin=min(int(hour / grid.dt + 1e-9), grid.bins_per_day - 1 if hasattr(grid, "bins_per_day") else 47),
               blocked=";".join(map(str, sorted(stored_blocked))), solver=mode, base_solver=snap["base_mode"],
               stored_solver=row["solver"],
               dispatch_basis_mw=float(grid.case.dispatch_total(base, ev, off)), gen_setpoint_nonslack_mw=gen_set,
               gen_nonslack_mw=res_gen, slack_p_mw=slack, gen_total_mw=res_gen + slack, demand_connected_mw=dem,
               losses_mw=res_gen + slack - dem, capacity_mw=float(grid.case.capacity_mw),
               demand_total_incl_dark_mw=float(sum(base.values()) + sum(ev.values())),
               bus4_in_service=bool(net.bus.in_service.iloc[3]))
    for i, n in enumerate(LN):
        rec[f"{n}_in_service"] = bool(net.line.in_service.iloc[i])
    for d_ in D:
        rec[f"ev_d{d_}"] = float(ev[d_]); rec[f"base_d{d_}"] = float(base[d_])
    for b in range(len(vm)):
        rec[f"V_EV_b{b+1}"] = float(vm[b]); rec[f"V_0_b{b+1}"] = float(snap["base_vm"][b])
    for i, n in enumerate(LN):
        rec[f"load_pct_{n}"] = float(line[i])
    iv.append(rec)

# day_frames: replayed and stored-value versions
agg = pd.read_csv(RUN_DIR / "aggregated_metrics.csv", low_memory=False)
dtype = agg.drop_duplicates("day").set_index("day")["day_type"].to_dict()
ndays = int(cfg["simulation"]["num_days"])
fr, br, lr = [], [], []
for d_ in range(1, ndays + 1):
    a, b, c = grid.day_frames(d_, dtype[d_]); fr.append(a); br.append(b); lr.append(c)
F, B, L = pd.concat(fr, ignore_index=True), pd.concat(br, ignore_index=True), pd.concat(lr, ignore_index=True)
replayed_intervals = grid.intervals
grid.intervals = stored_snaps
F2 = pd.concat([grid.day_frames(d_, dtype[d_])[0] for d_ in range(1, ndays + 1)], ignore_index=True)
grid.intervals = replayed_intervals

KEYS = ["day", "district_id", "time_bin"]
gate = dict(run=run, version=VERSION, mode=MODE, src=str(SRC), engine_file=evcn.__file__,
            original_power=orig_power, replay_power={k: cfg["power"][k] for k in orig_power},
            n_intervals=len(rows), interval_maxdiff_all=maxd, interval_maxdiff_outside_outage=outside,
            solver_mismatch=solver_mismatch[:20], n_solver_mismatch=len(solver_mismatch),
            schedule_mismatch=sched_mismatch[:5], n_schedule_mismatch=len(sched_mismatch))
# NVD/TLR from replay vs NVD/TLR from the stored full precision interval values, same day_frames code
m = F.merge(F2, on=KEYS, suffixes=("", "_st"))
fp = {}
for col in ["nvd_abs", "nvd_delta", "nvd_below_floor", "nvd_paper", "tlr", "energized_fraction"]:
    x, y = m[col].astype(float).values, m[col + "_st"].astype(float).values
    fp[col] = float(np.nanmax(np.abs(x - y))) if len(x) else float("nan")
gate["districtstep_vs_storedjsonl_maxdiff"] = fp
# vs stored CSVs (written with 6 decimals)
m = F.merge(agg, on=KEYS, suffixes=("", "_csv"))
cs = {}
for col in ["base_load_mw", "ev_load_mw", "total_load_mw", "system_total_load_mw", "nvd_abs", "nvd_delta", "nvd_paper", "tlr",
            "energized_fraction"]:
    cs[col] = float(np.nanmax(np.abs(m[col].astype(float).values - m[col + "_csv"].astype(float).values)))
for col in ["nvd_valid", "tlr_valid", "power_flow_mode", "base_power_flow_mode", "over_generation_limit", "outage_active"]:
    cs[col + "_n_differ"] = int((m[col].astype(str) != m[col + "_csv"].astype(str)).sum())
gate["districtstep_vs_aggregated_metrics_csv"] = cs
gate["n_districtsteps_compared"] = int(len(m))
bv = pd.read_csv(RUN_DIR / "bus_voltages.csv"); ll = pd.read_csv(RUN_DIR / "line_loading.csv")
mb = B.merge(bv, on=["day", "time_bin", "bus_id"], suffixes=("", "_csv"))
ml = L.merge(ll, on=["day", "time_bin", "line_id"], suffixes=("", "_csv"))
gate["bus_voltages_csv_maxdiff"] = {c: float(np.nanmax(np.abs(mb[c] - mb[c + "_csv"]))) for c in ("vm_pu", "base_vm_pu")}
gate["line_loading_csv_maxdiff"] = {c: float(np.nanmax(np.abs(ml[c] - ml[c + "_csv"]))) for c in ("loading_percent", "tlr")}
gate["n_bus_rows"], gate["n_line_rows"] = int(len(mb)), int(len(ml))
gate["n_nonac_intervals"] = int(sum(r["solver"] != "ac" for r in iv))
gate["n_nonac_base_intervals"] = int(sum(r["base_solver"] != "ac" for r in iv))
gate["solver_calls"] = int(grid.solver_calls)
gate["wall_s"] = round(time.time() - t0, 1)
gate["physical_trajectory_rerun"] = False
gate["analysis_kind"] = "recorded-electrical-replay" if MODE == "orig" else "isolated-area-electrical-replay"
gate["raw_grid_unchanged_claim"] = MODE == "orig"
gate["note"] = "The isolated-area option changes the grid representation for replay only; movement, sessions and stored loads are not rerun."
gate["runtime_source_sha256"] = {str(p.relative_to(SRC)): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(SRC.rglob("*.py"))}
gate["input_observations_sha256"] = hashlib.sha256((RUN_DIR / "grid_interval_observations.jsonl").read_bytes()).hexdigest()
gate["input_configuration_sha256"] = hashlib.sha256((RUN_DIR / "config_snapshot.json").read_bytes()).hexdigest()

pd.DataFrame(iv).to_csv(OUT / "intervals.csv.gz", index=False, float_format="%.17g")
keep = ["day", "day_type", "district_id", "time_bin", "hour_of_day", "base_load_mw", "ev_load_mw", "total_load_mw",
        "system_total_load_mw", "generation_headroom_mw", "over_generation_limit", "outage_active", "nvd_abs", "nvd_delta",
        "nvd_paper", "energized_fraction", "nvd_valid", "tlr_valid", "tlr", "nvd_delta_censored", "power_flow_mode",
        "base_power_flow_mode"]
F[keep].to_csv(OUT / "district_steps.csv.gz", index=False, float_format="%.17g")
B.to_csv(OUT / "bus_steps.csv.gz", index=False, float_format="%.17g")
L.to_csv(OUT / "line_steps.csv.gz", index=False, float_format="%.17g")
(OUT / "gate.json").write_text(json.dumps(gate, indent=1, default=str))
print("DONE", VERSION, MODE, run, gate["wall_s"], "nonac", gate["n_nonac_intervals"], "maxdiff", maxd, flush=True)
