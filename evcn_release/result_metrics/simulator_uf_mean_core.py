"""Original UF normal-profile/curve calculation with a run-map input adapter.

The supplied episode records are used by the unchanged preparation function;
only UF fields from this calculation enter the reported-mean result.
"""
from __future__ import annotations
import json
from pathlib import Path
from functools import lru_cache
import numpy as np
import pandas as pd
from ..recording import csv_path
GRID_MIN, WINDOW_MIN, MIN_EP, UF_FLOOR = 10, 60, 10, 0.05
SLOTS, CITY_THRESHOLD = 144, 12
_RUN_MAP = {}

def bind(run_map):
    """Bind read-only raw and selected records for one analysis invocation."""
    global _RUN_MAP
    _RUN_MAP = run_map
    prepare.cache_clear()
    normal_profile.cache_clear()

def run_dir(run):
    return Path(_RUN_MAP[run]["raw"])

def episodes_file(run):
    return csv_path(Path(_RUN_MAP[run]["records"]), "charging_episodes.csv")

def _csv(directory, name, **kwargs):
    directory = Path(directory)
    if name == "aggregated_metrics.csv":
        entry = next(item for item in _RUN_MAP.values() if Path(item["raw"]) == directory)
        directory = Path(entry["records"])
    return pd.read_csv(csv_path(directory, name), low_memory=False, **kwargs)

def _ws(times, weights, sums, grid, wh):
    t = np.asarray(times, float)
    if t.size == 0:
        z = np.zeros(len(grid))
        return z, z.copy()
    o = np.argsort(t)
    t = t[o]
    w = np.nan_to_num(np.asarray(weights, float)[o])
    s = np.nan_to_num(np.asarray(sums, float)[o])
    cw = np.r_[0.0, np.cumsum(w)]
    cs = np.r_[0.0, np.cumsum(s)]
    hi = np.searchsorted(t, grid, side="right")
    lo = np.searchsorted(t, grid - wh, side="right")
    return cw[hi] - cw[lo], cs[hi] - cs[lo]


@lru_cache(maxsize=16)
def prepare(run: str) -> dict:
    p = run_dir(run)
    cfg = json.loads((p / "config_snapshot.json").read_text())
    warm = int(cfg["simulation"]["warmup_days"])
    cols = {"day", "day_type", "district_id", "time_bin", "hour_of_day", "uf", "ev_load_mw", "num_chargers"}
    agg = _csv(p, "aggregated_metrics.csv", usecols=lambda c: c in cols)
    agg = agg[agg.day > warm].copy()
    agg["rel_day"] = agg.day - warm
    agg["t"] = (agg.rel_day - 1) * 24.0 + agg.hour_of_day
    days = sorted(agg.rel_day.unique())
    H = len(days) * 24.0
    o = cfg.get("outage") or {}
    out = None
    agg["uf_ok"] = agg.uf
    if o.get("enabled"):
        s = (int(o["injection_day"]) - 1 - warm) * 24.0 + float(o["outage_start_hour"])
        out = {"start": s, "end": s + float(o["outage_duration_h"]), "districts": [int(d) for d in o["outage_districts"]]}
        dark = agg.district_id.isin(out["districts"]) & (agg.t >= out["start"]) & (agg.t < out["end"])
        agg["uf_ok"] = agg.uf.where(~dark)
    dists = sorted(int(d) for d in agg.district_id.unique())
    city = len(dists) > CITY_THRESHOLD
    if city:
        ports = agg["num_chargers"] if "num_chargers" in agg else pd.Series(1.0, index=agg.index)
        g = agg.assign(ufw=agg.uf_ok * ports, portw=ports.where(agg.uf_ok.notna()))
        c = g.groupby(["rel_day", "hour_of_day"], as_index=False).agg(
            t=("t", "first"), time_bin=("time_bin", "first"), day_type=("day_type", "first"),
            ev_load_mw=("ev_load_mw", "sum"), ufw=("ufw", "sum"), portw=("portw", "sum"))
        c["uf_ok"] = c.ufw / c.portw.where(c.portw > 0)
        c["uf"] = c.uf_ok
        c["district_id"] = 0
        agg = pd.concat([agg, c.drop(columns=["ufw", "portw"])], ignore_index=True, sort=False)
    grid = np.arange(1, int(round(H * 60 / GRID_MIN)) + 1) * (GRID_MIN / 60.0)
    ep = pd.read_csv(episodes_file(run))
    ep["t"] = ep.start_h - warm * 24.0
    win = {}
    for d in dists:
        e = ep[ep.district_id == d]
        conn = e.connected.astype(bool).to_numpy()
        rN, rS = _ws(e.t, np.ones(len(e)), e.first_attempt_success.astype(float), grid, WINDOW_MIN / 60)
        wN, wS = _ws(e.t, conn.astype(float), np.where(conn, e.waiting_time_min.to_numpy(float), 0.0), grid, WINDOW_MIN / 60)
        _, uS = _ws(e.t, np.ones(len(e)), (~conn).astype(float), grid, WINDOW_MIN / 60)
        win[d] = dict(rN=rN, rS=rS, wN=wN, wS=wS, uS=uS)
    if city:
        win[0] = {k: sum(win[d][k] for d in dists) for k in ("rN", "rS", "wN", "wS", "uS")}
    base = agg[agg.district_id != 0]
    dt = base.groupby("rel_day").day_type.first().to_dict() if "day_type" in base else {}
    k = np.round(grid * 60 / GRID_MIN).astype(int)
    return dict(cfg=cfg, warm=warm, agg=agg, grid=grid, win=win, dists=([0] + dists) if city else dists, outage=out,
                day_type=dt, slot=k % SLOTS, grid_day=(k - 1) // SLOTS + 1, city=city)


def ratio(S, N):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(N >= MIN_EP, S / np.maximum(N, 1e-12), np.nan)


@lru_cache(maxsize=8)
def normal_profile(run: str):
    n = prepare(run)
    uf = n["agg"].groupby(["day_type", "time_bin", "district_id"]).uf.mean()
    dts = np.array([n["day_type"].get(int(x), "weekday") for x in n["grid_day"]])
    prof = {}
    for d, w in n["win"].items():
        f = pd.DataFrame({"dt": dts, "slot": n["slot"], "N": w["rN"], "S": w["rS"], "wN": w["wN"], "wS": w["wS"], "uS": w["uS"]})
        prof[d] = f.groupby(["dt", "slot"])[["N", "S", "wN", "wS", "uS"]].sum()
    return uf, prof


def curves(run: str, normal: str) -> dict:
    """Per district id (0 = Berlin city line): 10-min grid t with rconn, rconn_n (normal profile), drconn, wt, wt_n,
    n (requests in window), unserved (requests in window that never connect); half-hour t_uf with uf, uf_n, uf_inc, load."""
    r = prepare(run)
    ufp, prof = normal_profile(normal)
    dts = np.array([r["day_type"].get(int(x), "weekday") for x in r["grid_day"]])
    key = pd.MultiIndex.from_arrays([dts, r["slot"]])
    a = r["agg"]
    res = {}
    for d in r["dists"]:
        w = r["win"][d]
        P = prof[d].reindex(key).fillna(0.0)
        rc = ratio(w["rS"], w["rN"])
        rc0 = ratio(P.S.to_numpy(), P.N.to_numpy())
        wt = ratio(w["wS"], w["wN"])
        wt0 = ratio(P.wS.to_numpy(), P.wN.to_numpy())
        g = a[a.district_id == d].sort_values("t")
        ufn = np.array([ufp.get((x, int(tb), d), np.nan) for x, tb in zip(g.day_type, g.time_bin)])
        inc = np.maximum(0.0, 100 * (g.uf_ok.to_numpy(float) - ufn) / np.maximum(ufn, UF_FLOOR))
        res[d] = dict(t=r["grid"].astype(np.float32), rconn=rc.astype(np.float32), rconn_n=rc0.astype(np.float32),
                      drconn=(rc - rc0).astype(np.float32), wt=wt.astype(np.float32), wt_n=wt0.astype(np.float32),
                      n=w["rN"].astype(np.float32), unserved=w["uS"].astype(np.float32),
                      t_uf=g.t.to_numpy(np.float32), uf=g.uf_ok.to_numpy(np.float32), uf_n=ufn.astype(np.float32),
                      uf_inc=inc.astype(np.float32), load=g.ev_load_mw.to_numpy(np.float32))
    return {"run": run, "normal": normal, "outage": r["outage"], "warm": r["warm"], "city": r["city"], "districts": res}
