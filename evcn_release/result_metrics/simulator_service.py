"""Simulator-paper driver service calculation, separate from engine proxies.

The waiting-chain, towing, episode-count and half-hour rules are retained from
its original figure scorer. The wrapper selects inputs and an explicit time
origin/grid; it does not introduce new behavioural or service definitions.
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd
from ..recording import csv_path, file_sha256

PRIV = ["home_power_outage", "work_power_outage"]
SOURCE_CALCULATION_SHA256 = "1d9bd649e354a3c5a318eea4bb6306dc363469904b923bc88ba2860610103ed8"


def _read(directory: Path, name: str, usecols):
    """Read the requested fields; accept the engine's short header only if empty."""
    path = csv_path(Path(directory), name)
    columns = pd.read_csv(path, nrows=0).columns
    if not set(usecols).issubset(columns):
        data = pd.read_csv(path, low_memory=False)
        if len(data):
            raise ValueError(f"Nonempty {name} lacks fields required by the paper service calculation.")
        data = data.reindex(columns=usecols)
    else:
        data = pd.read_csv(path, usecols=usecols, low_memory=False)
    for column in ["agent_id", "day", "district_id"]:
        if column in data:
            data[column] = pd.to_numeric(data[column], errors="raise").astype(int)
    for column in ["start_h", "connect_h", "time_h", "requested_start_time_h", "service_start_time_h",
                   "station_arrival_time_h", "queue_wait_h", "start_time_h", "reroute_travel_time_h", "soc_percent"]:
        if column in data:
            data[column] = pd.to_numeric(data[column], errors="coerce").astype(float)
    return data


def score_run(raw_directory: Path, selected_directory: Path, units: dict, steps, origin_h: float = 0.0):
    """Return the original per-area waiting/connection sums on the supplied grid."""
    raw_directory, selected_directory = Path(raw_directory), Path(selected_directory)
    STEPS = np.asarray(steps, dtype=float)
    if not len(STEPS) or not np.allclose(np.diff(STEPS), 0.5, rtol=0, atol=1e-12):
        raise ValueError("The supplied paper service rule requires a nonempty half-hour reporting grid.")
    t0 = float(origin_h)
    def piece_matrix(a, b, base):
        """EVs x steps: waiting so far (min) at the end of each step where [a, b] overlaps the step or ends in it; NaN else."""
        a, b, base = (np.asarray(x, float)[:, None] for x in (a, b, base))
        s, e = STEPS[None, :], STEPS[None, :] + 0.5
        on = (a < e) & (b >= s)
        return np.where(on, base + 60.0 * (np.minimum(b, e) - a), np.nan)

    def sums(mat, dist, units):
        """per unit (a district, or the Berlin ring pooled): sum and count per step of an EVs x steps matrix."""
        out = {}
        for d, members in units.items():
            m = mat[np.isin(np.asarray(dist), members)]
            out[d] = (np.nansum(m, 0), np.isfinite(m).sum(0).astype(float))
        return out

    ep = _read(selected_directory, "charging_episodes.csv",
                     usecols=["agent_id", "start_h", "district_id", "first_attempt_success", "connected", "connect_h",
                              "waiting_time_min"])
    ce = _read(raw_directory, "charging_events.csv",
                     usecols=["agent_id", "day", "district_id", "location_kind", "service_start_time_h", "start_time_h", "queue_wait_h",
                              "reroute_travel_time_h"])
    for col in ("queue_wait_h", "reroute_travel_time_h"):
        ce[col] = pd.to_numeric(ce[col], errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
    ce["t"] = (ce.day - 1) * 24.0 + ce.service_start_time_h.fillna(ce.start_time_h)
    ce["qrr"] = ce.queue_wait_h + ce.reroute_travel_time_h
    de = _read(selected_directory, "deferred_events.csv",
                     usecols=["agent_id", "day", "time_h", "requested_start_time_h", "service_start_time_h",
                              "station_arrival_time_h", "queue_wait_h", "reason"])
    de = de[de.reason != "simulation_horizon"].copy()
    d0 = (de.day - 1) * 24.0
    de["t"] = d0 + de.requested_start_time_h.fillna(de.time_h)
    de["end"] = np.maximum(d0 + de.service_start_time_h.fillna(de.station_arrival_time_h + de.queue_wait_h.fillna(0.0))
                           .fillna(de.time_h), de.t)
    st = _read(selected_directory, "stranded_events.csv", usecols=["agent_id", "day", "time_h", "district_id", "reason", "soc_percent"])
    s0 = st[(~st.reason.isin(PRIV)) & (st.soc_percent <= 0.5)].copy()
    s0["ts"] = (s0.day - 1) * 24.0 + s0.time_h
    s0 = s0.sort_values(["agent_id", "ts"]).reset_index(drop=True)
    s0["T"] = [np.random.default_rng([20261028, int(a), int(d)]).uniform(15.0, 60.0) for a, d in zip(s0.agent_id, s0.day)]
    # ---------------- give up time of every request: end of the last failed attempt from its start to the next request
    ep = ep.sort_values(["agent_id", "start_h"]).reset_index(drop=True)
    ep["eid"] = np.arange(len(ep))
    ep["next_start"] = ep.groupby("agent_id").start_h.shift(-1).fillna(np.inf)
    a = pd.merge_asof(de.sort_values("t"), ep[["agent_id", "start_h", "eid", "next_start"]].sort_values("start_h"),
                      left_on="t", right_on="start_h", by="agent_id", direction="backward")
    a = a[a.t < a.next_start]
    gu = a.groupby("eid").end.max()
    ep["giveup"] = gu.reindex(ep.eid).to_numpy()
    ep["giveup"] = np.fmax(ep.giveup.fillna(ep.start_h), ep.start_h)
    # ---------------- strandings: last request before the stranding after the last plug in and previous stranding
    s0["prev_s"] = s0.groupby("agent_id").ts.shift()
    # last plug in strictly before the stranding (the towed car plugs in at the logged stranding time itself)
    lp = pd.merge_asof(s0[["agent_id", "ts"]].assign(tq=s0.ts - 1e-6).reset_index().sort_values("tq"),
                       ce[["agent_id", "t"]].sort_values("t"), left_on="tq", right_on="t", by="agent_id",
                       direction="backward").set_index("index").t
    s0["lo"] = pd.Series(np.fmax(lp.reindex(s0.index).to_numpy(float), s0.prev_s.to_numpy(float))).fillna(-np.inf)
    last = pd.merge_asof(s0[["agent_id", "ts"]].reset_index().sort_values("ts"),
                         ep[["agent_id", "start_h", "eid"]].sort_values("start_h"), left_on="ts", right_on="start_h",
                         by="agent_id", direction="backward", allow_exact_matches=False).set_index("index")
    s0["eid"] = last.eid.reindex(s0.index)
    e_last = ep.set_index("eid").reindex(s0.eid.fillna(-1).astype(int).to_numpy())
    chain = (s0.eid.notna().to_numpy() & (e_last.start_h.to_numpy() > s0.lo.to_numpy())
             & ~(e_last.connected.fillna(False).astype(bool).to_numpy() & (e_last.connect_h.to_numpy() <= s0.ts.to_numpy())))
    a1 = np.where(chain, e_last.start_h.to_numpy(), np.nan)
    g = np.where(chain, np.minimum(e_last.giveup.to_numpy(), s0.ts.to_numpy()), np.nan)
    search_min = np.where(chain, 60.0 * (g - a1), 0.0)
    sdist = np.where(chain, e_last.district_id.to_numpy(), s0.district_id.to_numpy())
    rel = lambda x: np.asarray(x, float) - t0  # noqa: E731
    m1 = piece_matrix(rel(np.where(chain, a1, np.inf)), rel(np.where(chain, g, -np.inf)), np.zeros(len(s0)))
    m2 = piece_matrix(rel(s0.ts), rel(s0.ts + s0["T"] / 60.0), search_min)
    st_mat = np.fmax(m1, m2)
    # Accumulate charging-event waits, including zero-wait home/work events,
    # and depleted vehicles' search/towing waits. Reliability counts first-attempt
    # successes and includes one failed observation per vehicle in each towing step.
    edges = np.append(STEPS, STEPS[-1] + 0.5)

    def hist(times, dist, w=None):
        times, dist = np.asarray(times, float), np.asarray(dist)
        out = {}
        for d, mem in units.items():
            m = np.isin(dist, mem)
            out[d] = np.histogram(rel(times[m]), edges, weights=None if w is None else np.asarray(w, float)[m])[0].astype(float)
        return out
    wv = (ce.qrr > 0).to_numpy()
    x = ce[wv]
    w_p12 = sums(piece_matrix(rel(x.t - x.qrr), rel(x.t), np.zeros(len(x))), x.district_id.to_numpy(), units)
    z3 = hist(ce[~wv].t, ce[~wv].district_id)
    st_s = sums(st_mat, sdist, units)
    tow = piece_matrix(rel(s0.ts), rel(s0.ts + s0["T"] / 60.0), np.zeros(len(s0)))
    tow_n = {d: np.isfinite(tow[np.isin(sdist, mem)]).sum(0).astype(float) for d, mem in units.items()}
    rel_n = hist(ep.start_h, ep.district_id)
    rel_s = hist(ep.start_h, ep.district_id, ep.first_attempt_success.astype(float))
    res = {}
    for d in units:
        res[d] = dict(wS=w_p12[d][0] + st_s[d][0], wN=w_p12[d][1] + z3[d] + st_s[d][1],
                      rN=rel_n[d] + tow_n[d], rS=rel_s[d], tow_n=tow_n[d])
    info = dict(n_strand=len(s0), n_chain=int(chain.sum()))
    return res, info


def area_units(raw_directory: Path) -> dict:
    frame = pd.read_csv(csv_path(Path(raw_directory), "aggregated_metrics.csv"), usecols=["district_id"])
    return {int(d): [int(d)] for d in sorted(frame.district_id.dropna().unique()) if int(d) > 0}


def _pools(results: dict, groups: dict | None = None) -> dict:
    output = dict(results)
    all_areas = sorted(results)
    pools = {"0": all_areas, **(groups or {})}
    for name, members in pools.items():
        if not members or set(members) - set(all_areas):
            raise ValueError(f"Reporting group {name!r} contains unknown or no areas.")
        output[str(name)] = {key: sum(results[d][key] for d in members) for key in results[all_areas[0]]}
    return output


def indicator_frame(results: dict, steps, origin_h: float, warmup_days: int, groups: dict | None = None):
    """Pool sums before division; keep no-request reliability distinct from zero."""
    frames = []
    absolute = np.asarray(steps, float) + float(origin_h)
    day = np.floor(absolute / 24.0).astype(int) + 1
    for unit, value in _pools(results, groups).items():
        with np.errstate(divide="ignore", invalid="ignore"):
            reliability = np.where(value["rN"] > 0, value["rS"] / np.maximum(value["rN"], 1e-12), np.nan)
            waiting = np.where(value["wN"] > 0, value["wS"] / np.maximum(value["wN"], 1), 0.0)
        frames.append(pd.DataFrame({"unit_id": str(unit), "relative_time_h": steps, "absolute_time_h": absolute,
                                    "relative_interval_end_h": np.asarray(steps) + 0.5,
                                    "absolute_interval_end_h": absolute + 0.5,
                                    "day": day, "production": day > int(warmup_days),
                                    "connection_success_sum": value["rS"], "connection_observation_count": value["rN"],
                                    "waiting_sum_min": value["wS"], "waiting_observation_count": value["wN"],
                                    "connection_reliability": reliability, "waiting_time_min": waiting}))
    return pd.concat(frames, ignore_index=True)


def write_indicators(raw_directory: Path, selected_directory: Path) -> dict:
    """Automatically write the full service rule on clock-aligned run steps."""
    raw_directory, selected_directory = Path(raw_directory), Path(selected_directory)
    config = json.loads((raw_directory / "config_snapshot.json").read_text())
    days = int(config["simulation"]["num_days"])
    steps = np.arange(0.0, days * 24.0, 0.5)
    result, info = score_run(raw_directory, selected_directory, area_units(raw_directory), steps, 0.0)
    frame = indicator_frame(result, steps, 0.0, int(config["simulation"].get("warmup_days", 0)))
    frame.to_csv(selected_directory / "service_indicators.csv", index=False)
    metadata = {"definition": "Simulator-paper charging-event waits plus specified search/towing observations; episode first-attempt successes plus stranded towing observations",
                "source_calculation_sha256": SOURCE_CALCULATION_SHA256,
                "implementation_sha256": file_sha256(Path(__file__)),
                "reporting_grid": "clock-aligned", "origin_h": 0.0, "step_h": 0.5,
                "grid_start_h": 0.0, "grid_stop_h_exclusive": days * 24.0,
                "warmup_days": int(config["simulation"].get("warmup_days", 0)),
                "unit_zero": "Pooled network sums divided after pooling; positive unit IDs are individual areas.",
                "depleted_soc_threshold_percent": 0.5, "towing_minutes": [15.0, 60.0],
                "towing_random_key": [20261028, "agent_id", "day"], "included_strandings": info,
                "no_request_reliability": "NaN", "no_waiting_observation_mean_min": 0.0,
                "primary_service_file": "service_indicators.csv",
                "time_labels": "relative_time_h and absolute_time_h are interval starts; interval_end columns supply the paper/dashboard plotting labels.",
                "episode_metrics_scope": "Auxiliary connected-episode summary; not the complete figure service definition.",
                "paper_grid_note": "Use measure-service --grid paper for the original onset-relative grid; the paired outage supplies the origin for both runs."}
    (selected_directory / "SERVICE_INDICATOR_DEFINITION.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def measure_pair(normal: Path, outage: Path, normal_records: Path, outage_records: Path,
                 output: Path, grid: str = "paper", groups: dict | None = None) -> dict:
    """Recalculate one matched normal/outage pair with the retained figure rule."""
    normal, outage, normal_records, outage_records, output = map(Path, (normal, outage, normal_records, outage_records, output))
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite an existing service comparison.")
    for source in [normal, outage, normal_records, outage_records]:
        if output.resolve() == source.resolve() or source.resolve().is_relative_to(output.resolve()) or output.resolve().is_relative_to(source.resolve()):
            raise ValueError("Keep service comparison outputs separate from supplied raw and selected records.")
    nc = json.loads((normal / "config_snapshot.json").read_text())
    oc = json.loads((outage / "config_snapshot.json").read_text())
    if nc.get("seed") != oc.get("seed"):
        raise ValueError("The normal and outage references must have the same simulation seed.")
    settings = oc.get("outage") or {}
    if not settings.get("enabled"):
        raise ValueError("The outage reference must identify an enabled outage and its onset.")
    onset = (int(settings["injection_day"]) - 1) * 24.0 + float(settings["outage_start_hour"])
    if grid == "paper":
        origin, steps = onset, np.arange(-12.0, 96.0, 0.5)
    elif grid == "clock":
        origin = 0.0
        steps = np.arange(0.0, min(int(nc["simulation"]["num_days"]), int(oc["simulation"]["num_days"])) * 24.0, 0.5)
    else:
        raise ValueError("Unknown service reporting grid.")
    units = area_units(outage)
    if units != area_units(normal):
        raise ValueError("Normal and outage references have different area identifiers.")
    ns, ni = score_run(normal, normal_records, units, steps, origin)
    os_, oi = score_run(outage, outage_records, units, steps, origin)
    nf = indicator_frame(ns, steps, origin, int(nc["simulation"].get("warmup_days", 0)), groups)
    of = indicator_frame(os_, steps, origin, int(oc["simulation"].get("warmup_days", 0)), groups)
    comparison = of.merge(nf, on=["unit_id", "relative_time_h", "absolute_time_h", "relative_interval_end_h", "absolute_interval_end_h", "day"], suffixes=("_outage", "_normal"), validate="one_to_one")
    comparison["connection_reliability_change"] = comparison.connection_reliability_outage - comparison.connection_reliability_normal
    comparison["waiting_time_change_min"] = comparison.waiting_time_min_outage - comparison.waiting_time_min_normal
    output.mkdir(parents=True, exist_ok=True)
    nf.to_csv(output / "normal_service_indicators.csv", index=False)
    of.to_csv(output / "outage_service_indicators.csv", index=False)
    comparison.to_csv(output / "matched_service_changes.csv", index=False)
    definition = {"source_calculation_sha256": SOURCE_CALCULATION_SHA256, "grid": grid, "origin_h": origin,
                  "implementation_sha256": file_sha256(Path(__file__)),
                  "outage_onset_absolute_h": onset,
                  "same_outage_origin_applied_to_normal": True, "step_h": 0.5,
                  "relative_start_h": float(steps[0]), "relative_stop_h_exclusive": float(steps[-1] + 0.5),
                  "reported_outcome_window_after_onset_h": [0.0, float(settings["outage_duration_h"]) + 48.0],
                  "reported_window_selection": "Subtract outage onset, then select interval starts >=0 and <outage duration plus48h; plotting uses interval ends.",
                  "reported_window_fully_covered": float(steps[-1] + 0.5) + origin >= onset + float(settings["outage_duration_h"]) + 48.0,
                  "seed": oc.get("seed"), "groups": groups or {}, "normal_info": ni, "outage_info": oi,
                  "normal_configuration_sha256": file_sha256(normal / "config_snapshot.json"),
                  "outage_configuration_sha256": file_sha256(outage / "config_snapshot.json"),
                  "scope": "One matched seed and explicitly stated grid; not a ten-replication mean or a newly simulated trajectory."}
    (output / "SERVICE_COMPARISON.json").write_text(json.dumps(definition, indent=2) + "\n")
    return definition
