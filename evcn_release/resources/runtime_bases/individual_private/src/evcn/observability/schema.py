"""Versioned event schema for engine observability.

A "tick" event currently corresponds to one simulated *day* of output, with
per-time-bin metric arrays. The visualization frontend animates the bins
client-side at user-controlled speed.

Event types:
    "run_start"   - emitted once at the start of a run
    "tick"        - emitted at the end of each simulated day
    "run_end"     - emitted once when the run finishes
    "error"       - emitted if the engine raises before completion

All events carry:
    schema_version : int
    type           : str
    run_id         : str
    scenario_id    : str
    wall_time      : float (unix seconds)

`tick` event additional fields:
    day             : int (1-based)
    day_type        : "weekday" | "weekend"
    num_time_bins   : int
    time_step_min   : int
    bins            : list[dict]   # one per time_bin
        each: time_bin, hour_of_day, ev_load_mw, base_load_mw,
              total_load_mw, generation_capacity_mw, generation_headroom_mw,
              peak_line_tlr, max_nvd_delta, eevd, eevp, eevc, stranded
    districts       : list[dict]   # per (district_id, time_bin) summary
        each: district_id, time_bin, hour_of_day, ev_load_mw, base_load_mw,
              min_vm_pu, peak_line_tlr, n_def, n_strd
    stations        : list[dict] | None   # active charging stations summary
    soc_hist        : dict | None         # bucketed SOC histogram, day-end
    metrics_day     : dict                # day-aggregated headline metrics
"""
from __future__ import annotations

import math
import time
from typing import Any, Iterable, Optional

import numpy as np
import pandas as pd

SCHEMA_VERSION = 1


def _safe_float(x: Any) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float("nan")
    if math.isnan(v) or math.isinf(v):
        return 0.0  # JSON-safe; consumers should treat 0 as "no data"
    return v


def _safe_int(x: Any) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def build_run_start_event(*, run_id: str, scenario_id: str, config_data: dict) -> dict:
    sim = config_data.get("simulation", {})
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "run_start",
        "run_id": run_id,
        "scenario_id": scenario_id,
        "wall_time": time.time(),
        "num_days": _safe_int(sim.get("num_days", 0)),
        "time_step_minutes": _safe_int(sim.get("time_step_minutes", 15)),
        "population_sample_size": _safe_int(config_data.get("population_sample_size", 0)),
        "outage_enabled": bool(config_data.get("outage", {}).get("enabled", False)),
    }


def build_run_end_event(*, run_id: str, scenario_id: str, status: str, output_paths: Optional[dict] = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "run_end",
        "run_id": run_id,
        "scenario_id": scenario_id,
        "wall_time": time.time(),
        "status": status,
        "output_paths": output_paths or {},
    }


def build_error_event(*, run_id: str, scenario_id: str, error: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "error",
        "run_id": run_id,
        "scenario_id": scenario_id,
        "wall_time": time.time(),
        "error": str(error)[:1000],
    }


def _system_bins(system_summary_day: pd.DataFrame) -> list[dict]:
    if system_summary_day is None or system_summary_day.empty:
        return []
    rows = []
    for _, r in system_summary_day.iterrows():
        rows.append({
            "time_bin": _safe_int(r.get("time_bin", 0)),
            "hour_of_day": _safe_float(r.get("hour_of_day", 0.0)),
            "ev_load_mw": _safe_float(r.get("system_ev_load_mw", 0.0)),
            "base_load_mw": _safe_float(r.get("system_base_load_mw", 0.0)),
            "total_load_mw": _safe_float(r.get("system_total_load_mw", 0.0)),
            "generation_capacity_mw": _safe_float(r.get("generation_capacity_mw", 0.0)),
            "generation_headroom_mw": _safe_float(r.get("generation_headroom_mw", 0.0)),
            "peak_line_tlr": _safe_float(r.get("peak_line_tlr", 0.0)),
            "max_nvd_delta": _safe_float(r.get("max_nvd_delta", 0.0)),
            "eevd": _safe_float(r.get("system_eevd", 0.0)),
            "eevp": _safe_float(r.get("system_eevp", 0.0)),
            "eevc": _safe_float(r.get("system_eevc", 0.0)),
            "stranded": _safe_float(r.get("system_stranded", 0.0)),
        })
    return rows


def _district_bins(merged_day: pd.DataFrame) -> list[dict]:
    if merged_day is None or merged_day.empty:
        return []
    rows = []
    cols = set(merged_day.columns)
    for _, r in merged_day.iterrows():
        out = {
            "district_id": _safe_int(r.get("district_id", 0)),
            "time_bin": _safe_int(r.get("time_bin", 0)),
            "hour_of_day": _safe_float(r.get("hour_of_day", 0.0)),
            "eevd": _safe_float(r.get("eevd", 0.0)) if "eevd" in cols else 0.0,
            "eevp": _safe_float(r.get("eevp", 0.0)) if "eevp" in cols else 0.0,
            "eevc": _safe_float(r.get("eevc", 0.0)) if "eevc" in cols else 0.0,
            "stranded": _safe_float(r.get("stranded", 0.0)) if "stranded" in cols else 0.0,
        }
        for k_in, k_out in [
            ("min_vm_pu", "min_vm_pu"),
            ("peak_line_tlr", "peak_line_tlr"),
            ("nvd_delta", "nvd_delta"),
        ]:
            if k_in in cols:
                out[k_out] = _safe_float(r.get(k_in, 0.0))
        for name in ("ev_load_mw", "uf", "r_conn_evt", "charging_attempts_evt", "charging_served_evt", "wt_h", "tlr"):
            if name in cols:
                out[name] = _safe_float(r.get(name))
        for name in ("power_flow_mode", "base_power_flow_mode"):
            if name in cols:
                out[name] = str(r.get(name))
        rows.append(out)
    return rows


def _soc_histogram(agents: Iterable[Any], n_buckets: int = 20) -> dict:
    socs = []
    for a in agents:
        v = getattr(a, "current_soc_percent", None)
        if v is not None:
            socs.append(float(v))
    if not socs:
        return {"buckets": [], "min": 0.0, "max": 100.0}
    arr = np.asarray(socs)
    edges = np.linspace(0.0, 100.0, n_buckets + 1)
    counts, _ = np.histogram(arr, bins=edges)
    return {
        "buckets": [
            {"low": float(edges[i]), "high": float(edges[i + 1]), "count": int(counts[i])}
            for i in range(n_buckets)
        ],
        "min": float(arr.min()),
        "max": float(arr.max()),
        "mean": float(arr.mean()),
        "n": int(arr.size),
    }


def build_tick_event(
    *,
    run_id: str,
    scenario_id: str,
    day: int,
    day_type: str,
    time_step_minutes: int,
    system_summary_day: Optional[pd.DataFrame],
    merged_day: Optional[pd.DataFrame],
    agents: Optional[Iterable[Any]] = None,
    deferred_events_today: Optional[list[dict]] = None,
    stranded_events_today: Optional[list[dict]] = None,
    outage_config: Optional[dict] = None,
) -> dict:
    bins = _system_bins(system_summary_day) if system_summary_day is not None else []
    district_bins = _district_bins(merged_day) if merged_day is not None else []

    # Annotate per-(district, time_bin) outage flags so the dashboard can
    # render greying/lightning glyphs without re-parsing config client-side.
    if outage_config and outage_config.get("enabled"):
        try:
            inj_day = int(outage_config.get("injection_day", 1))
            start_h = float(outage_config.get("outage_start_hour", 0.0))
            dur_h = float(outage_config.get("outage_duration_h", 0.0))
            districts = set(int(d) for d in (outage_config.get("outage_districts") or []))
            if dur_h > 0 and districts:
                start_abs = (inj_day - 1) * 24.0 + start_h
                end_abs = start_abs + dur_h
                for db in district_bins:
                    if db["district_id"] in districts and (
                        start_abs <= (day - 1) * 24.0 + db["hour_of_day"] < end_abs
                    ):
                        db["in_outage"] = True
        except Exception:
            pass

    metrics_day: dict[str, Any] = {}
    if bins:
        peak_ev_mw = max(b["ev_load_mw"] for b in bins)
        mean_ev_mw = sum(b["ev_load_mw"] for b in bins) / max(len(bins), 1)
        metrics_day["peak_ev_mw"] = peak_ev_mw
        metrics_day["mean_ev_mw"] = mean_ev_mw
        metrics_day["peak_total_mw"] = max(b["total_load_mw"] for b in bins)
    metrics_day["n_def_today"] = len(deferred_events_today or [])
    metrics_day["n_strd_today"] = len(stranded_events_today or [])
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "tick",
        "run_id": run_id,
        "scenario_id": scenario_id,
        "wall_time": time.time(),
        "day": _safe_int(day),
        "day_type": str(day_type),
        "num_time_bins": len(bins),
        "time_step_min": _safe_int(time_step_minutes),
        "bins": bins,
        "districts": district_bins,
        "soc_hist": _soc_histogram(agents) if agents is not None else None,
        "metrics_day": metrics_day,
        "outage": {
            "enabled": bool(outage_config.get("enabled", False)) if outage_config else False,
            "injection_day": int(outage_config.get("injection_day", 0)) if outage_config else 0,
            "start_hour": float(outage_config.get("outage_start_hour", 0.0)) if outage_config else 0.0,
            "duration_h": float(outage_config.get("outage_duration_h", 0.0)) if outage_config else 0.0,
            "districts": list(int(d) for d in (outage_config.get("outage_districts") or [])) if outage_config else [],
        } if outage_config else {"enabled": False},
    }
