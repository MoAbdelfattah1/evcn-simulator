"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import gc
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import evcnfig as E  # noqa: E402
import R1_common as C1  # noqa: E402  (v1 helpers, read only)
import dash  # noqa: E402

SIX = [f"R__normal__s{s}" for s in E.SEEDS10]
BER = [f"BE__normal__s{s}" for s in (42, 100042, 200042)]
N_EV = {"six": 35000, "ber": 65719}
DAYS = list(range(3, 10))
KM_EDGES = np.arange(0, 402, 10.0)
KWH_EDGES = np.arange(0, 81, 2.0)
REF = {"rli": (396.0, 446.0), "straub": (344.0, 383.0)}
ETA = 0.9  # charging efficiency of the engine: grid side energy = battery side energy / 0.9


def run_dir(run):
    return (E.BER / "runs" / run) if run.startswith("BE__") else (E.MAC / "runs" / run)


def _traces(run):
    """Per EV and day values; the full trace file (with distance_km) exists for replication s42 only, the other
    replications keep a slim trace without distance (kept by the campaign to save disk)."""
    d = run_dir(run)
    full = (d / "agent_day_traces.csv.gz").exists()
    f = d / ("agent_day_traces.csv.gz" if full else "agent_day_traces_slim.csv.gz")
    cols = ["agent_id", "day", "driving_energy_kwh", "charged_energy_kwh"] + (["day_type", "distance_km"] if full else [])
    t = pd.read_csv(f, usecols=cols)
    w = t[t.day.isin(DAYS)]
    agg = dict(drive=("driving_energy_kwh", "mean"), charged=("charged_energy_kwh", "mean"),
               charged_mwh=("charged_energy_kwh", "sum"), n=("agent_id", "size"))
    if full:
        agg.update(day_type=("day_type", "first"), km=("distance_km", "mean"))
    out = {"trace_day": w.groupby("day").agg(**agg), "drive": float(w.driving_energy_kwh.mean()),
           "charged": float(w.charged_energy_kwh.mean()), "n_ev": int(t.agent_id.nunique()), "has_km": full,
           "kwh_hist": np.histogram(w.driving_energy_kwh.clip(upper=KWH_EDGES[-1] - 1e-6), KWH_EDGES)[0]}
    out["trace_day"]["charged_mwh"] /= 1000.0
    if full:
        out["km"] = float(w.distance_km.mean())
        out["km_hist"] = np.histogram(w.distance_km.clip(upper=KM_EDGES[-1] - 1e-6), KM_EDGES)[0]
        out["km_q"] = w.distance_km.quantile([0.1, 0.25, 0.5, 0.75, 0.9]).to_dict()
        out["share_no_drive"] = float((w.distance_km <= 0).mean())
        out["kwh_per_km"] = float(w.driving_energy_kwh.sum() / w.distance_km.sum())
        out["ev_week_km_q"] = w.groupby("agent_id").distance_km.mean().quantile([0.1, 0.25, 0.5, 0.75, 0.9]).to_dict()
    return out


def _rconn(run):
    p = dash.prepare(run)
    grid = p["grid"]
    d = [k for k in p["win"] if k != 0]
    N = sum(p["win"][k]["rN"] for k in d)
    S = sum(p["win"][k]["rS"] for k in d)
    wN = sum(p["win"][k]["wN"] for k in d)
    wS = sum(p["win"][k]["wS"] for k in d)
    keep = grid <= 7 * 24
    with np.errstate(invalid="ignore", divide="ignore"):
        rc = np.where(N >= 10, S / np.maximum(N, 1e-9), np.nan)
        wt = np.where(wN >= 10, wS / np.maximum(wN, 1e-9), np.nan)
    dash.prepare.cache_clear()
    return {"t10": grid[keep], "rconn_pool": rc[keep], "wt_pool": wt[keep], "req_60": N[keep]}


def summary(run):
    f = E.CACHE / f"v2_r1_{run}.pkl"
    if f.exists():
        return pickle.loads(f.read_bytes())
    s = {"run": run}
    s.update(_traces(run))
    gc.collect()
    v1 = C1.summarise(run)
    for k in ("load_loc", "load_layer", "energy_day_layer", "sessions_day_layer", "rconn_week", "wait_week",
              "unserved_week", "stranded_week", "episodes_week", "uf", "ports", "rconn_day", "episodes_day"):
        s[k] = v1.get(k)
    s.update(_rconn(run))
    gc.collect()
    f.write_bytes(pickle.dumps(s))
    return s


def load():
    return {"six": [summary(r) for r in SIX], "ber": [summary(r) for r in BER]}


