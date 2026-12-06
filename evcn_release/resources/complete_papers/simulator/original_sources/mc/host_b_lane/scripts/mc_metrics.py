#!/usr/bin/env python3
"""Per-run Monte Carlo metrics, formulas copied unchanged from the gridfix34 Monte Carlo analysis:
  * window_metrics = SIMULATOR_NORMAL_OPERATION_MC_EXT_20261106_v1/scripts/analyze_ext.py run_metrics (days FIRST..LAST);
  * daily_metrics  = .../analysis/daily_21days/daily_metrics.py one (all days).
Only the window bounds became parameters, and inputs can come from a tar.zst archive or from a raw run folder.
"""
from __future__ import annotations

import io, subprocess, tarfile
from pathlib import Path

import pandas as pd

EVS = 35_000
NEED = {"energy_balance_per_bin.csv", "system_time_series.csv", "aggregated_metrics.csv", "stranded_events.csv",
        "charging_events.csv"}
OPTIONAL = {"station_queue_history.csv"}   # W20: written only with audit_outputs full; not produced in this campaign


def read_members(archive: str) -> dict[str, bytes]:
    proc = subprocess.Popen(["zstd", "-q", "-dc", str(archive)], stdout=subprocess.PIPE)
    got = {}
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
        for m in tf:
            n = m.name.rsplit("/", 1)[-1]
            if (n in NEED or n in OPTIONAL) and m.isfile():
                got[n] = tf.extractfile(m).read()
    proc.stdout.close(); proc.wait()
    missing = NEED - got.keys()
    if missing:
        raise RuntimeError(f"{archive}: missing {sorted(missing)}")
    return got


def read_folder(run_dir: Path) -> dict[str, bytes]:
    return {n: (Path(run_dir) / n).read_bytes() for n in NEED | OPTIONAL if (Path(run_dir) / n).is_file()}


def window_metrics(f: dict[str, bytes], FIRST: int = 8, LAST: int = 14) -> dict:
    SPAN = LAST - FIRST + 1
    rd = lambda n, **k: pd.read_csv(io.BytesIO(f[n]), **k)
    eb, st = rd("energy_balance_per_bin.csv"), rd("system_time_series.csv")
    ag = rd("aggregated_metrics.csv", usecols=["day", "district_id", "time_bin", "uf", "wt_h", "num_chargers",
                                                "charging_attempts_all_evt", "charging_served_all_evt",
                                                "arrival_rate_per_h"])
    se = rd("stranded_events.csv")
    e = eb[(eb.day >= FIRST) & (eb.day <= LAST)]
    s = st[(st.day >= FIRST) & (st.day <= LAST)]
    a = ag[(ag.day >= FIRST) & (ag.day <= LAST) & (ag.num_chargers > 0)].copy()
    uf = float((a.uf * a.num_chargers).sum() / a.num_chargers.sum())
    w = a.assign(weighted=a.uf * a.num_chargers).groupby(["day", "time_bin"], as_index=False).agg(
        weighted=("weighted", "sum"), chargers=("num_chargers", "sum"))
    arrival = float(a.arrival_rate_per_h.sum())
    out = {
        "energy_per_ev_kwh_day": float(e.delivered_kwh.sum() / SPAN / EVS),
        "peak_ev_load_mw": float(s.system_ev_load_mw.max()),
        "peak_total_load_mw": float(s.system_total_load_mw.max()),
        "mean_public_uf": uf,
        "peak_network_uf": float((w.weighted / w.chargers).max()),
        "served_share": float(a.charging_served_all_evt.sum() / a.charging_attempts_all_evt.sum()),
        "mean_wait_min": float((a.wt_h * a.arrival_rate_per_h).sum() / max(arrival, 1e-12)) * 60.0,
        "stranded": int(len(se[(se.day >= FIRST) & (se.day <= LAST)])) if "day" in se.columns else int(len(se)),
    }
    for d, g in a.groupby("district_id"):
        arr = float(g.arrival_rate_per_h.sum())
        out[f"d{d}_public_uf"] = float((g.uf * g.num_chargers).sum() / g.num_chargers.sum())
        out[f"d{d}_peak_public_uf"] = float(
            (g.assign(x=g.uf * g.num_chargers).groupby(["day", "time_bin"]).x.sum()
             / g.groupby(["day", "time_bin"]).num_chargers.sum()).max())
        att = float(g.charging_attempts_all_evt.sum())
        out[f"d{d}_served_share"] = float(g.charging_served_all_evt.sum() / att) if att else float("nan")
        out[f"d{d}_wait_min"] = float((g.wt_h * g.arrival_rate_per_h).sum() / max(arr, 1e-12)) * 60.0
    ce = rd("charging_events.csv", usecols=["day", "district_id", "location_kind", "energy_kwh"])
    ce = ce[(ce.day >= FIRST) & (ce.day <= LAST)]
    tot = float(ce.energy_kwh.sum())
    for k, v in ce.groupby("location_kind").energy_kwh.sum().items():
        out[f"share_{k}"] = float(v / tot)
    for d, v in ce.groupby("district_id").energy_kwh.sum().items():
        out[f"d{int(d)}_energy_mwh_week"] = float(v / 1000)
    if "station_queue_history.csv" in f:
        sq = rd("station_queue_history.csv", usecols=["station_id", "day", "uf"])
        sq = sq[(sq.day >= FIRST) & (sq.day <= LAST)]
        out["_station_uf"] = {int(k): float(v) for k, v in sq.groupby("station_id").uf.mean().items()}
    return out


def daily_metrics(f: dict[str, bytes]) -> dict:
    rd = lambda n, **k: pd.read_csv(io.BytesIO(f[n]), **k)
    eb, st = rd("energy_balance_per_bin.csv"), rd("system_time_series.csv")
    ag = rd("aggregated_metrics.csv", usecols=["day", "time_bin", "uf", "wt_h", "num_chargers", "arrival_rate_per_h"])
    se = rd("stranded_events.csv")
    a = ag[ag.num_chargers > 0].assign(w=lambda d: d.uf * d.num_chargers, q=lambda d: d.wt_h * d.arrival_rate_per_h)
    g = a.groupby("day")
    net = a.groupby(["day", "time_bin"]).agg(w=("w", "sum"), c=("num_chargers", "sum"))
    d = pd.DataFrame({
        "energy_per_ev_kwh": eb.groupby("day").delivered_kwh.sum() / EVS,
        "peak_ev_load_mw": st.groupby("day").system_ev_load_mw.max(),
        "mean_public_uf": g.w.sum() / g.num_chargers.sum(),
        "peak_network_uf": (net.w / net.c).groupby("day").max(),
        "queue_min": g.q.sum() / g.arrival_rate_per_h.sum() * 60,
        "stranded": se.groupby("day").size() if len(se) else pd.Series(dtype=float),
    }).fillna({"stranded": 0})
    return {int(k): v for k, v in d.to_dict("index").items()}


def all_metrics(f: dict[str, bytes]) -> dict:
    return {"w2": window_metrics(f, 8, 14), "w3": window_metrics(f, 15, 21), "daily": daily_metrics(f)}
