#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations
import os, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_table_options_duration_columns as base

OUT = Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"key_results/revision/r2_v1"
OUT.mkdir(parents=True, exist_ok=True)

RECOV_BAND = 40.0      # "back to near-normal" = within 40% of a normal day (matches the eye)
SUSTAIN_H = 24.0       # the worst curve must stay below the band for a full day (skips daily spikes)
UF_FLOOR = 0.05


def envelope_recovery(curves, duration):
    """Recovery = first time the WORST curve in the panel drops below RECOV_BAND and stays
    below it for SUSTAIN_H. Returns hours after restoration (or None if never)."""
    idx = sorted(set().union(*[set(c["t"]) for c in curves]))
    mat = np.vstack([pd.Series(c["v"], index=c["t"]).reindex(idx).fillna(0.0).to_numpy() for c in curves])
    env = smooth(np.nanmax(mat, axis=0))
    t = np.asarray(idx, float)
    n = int(round(SUSTAIN_H / 0.5)); pk = int(np.nanargmax(env))
    for i in range(pk, len(env) - n + 1):
        if np.nanmax(env[i:i + n]) < RECOV_BAND:
            return float(t[i] - duration)
    return None


def baseline():
    n = pd.read_csv(base.ROOT / "N1_normal_v3_14d_final_ng_nightch" / "aggregated_metrics.csv",
                    usecols=["day", "day_type", "time_bin", "district_id", "uf"])
    n = n[(n.day >= 3) & (n.district_id != 1)]
    return n.groupby(["day_type", "time_bin", "district_id"], as_index=False).uf.mean().rename(columns={"uf": "base_uf"})


def smooth(v, w=12):
    return pd.Series(v).rolling(w, center=True, min_periods=1).median().clip(lower=0.0).to_numpy()


def curve(reg, normal, districts, duration):
    p = reg[(districts, duration)]
    sd, sh, _ = base.outage_timing(p)
    df = pd.read_csv(p / "aggregated_metrics.csv",
                     usecols=["day", "day_type", "time_bin", "district_id", "hour_of_day", "uf"])
    df = df[(df.district_id != 1) & (~df.district_id.isin(districts))].merge(
        normal, on=["day_type", "time_bin", "district_id"], how="left")
    df["rel_h"] = (df.day - sd) * 24.0 + df.hour_of_day - sh
    df = df[df.rel_h >= 0.0].copy()
    df["incr"] = ((df.uf - df.base_uf) / df.base_uf.clip(lower=UF_FLOOR) * 100.0).clip(lower=0.0)
    # ORIGINAL look: continuous per-timestep curve = worst receiving district at each step, smoothed
    g = df.loc[df.groupby("rel_h").incr.idxmax()][["rel_h", "incr", "district_id"]].sort_values("rel_h")
    t = g.rel_h.to_numpy(float)
    v = smooth(g.incr.to_numpy())                    # smoothed continuous line (as before)
    dist = g.district_id.to_numpy(int)
    pk = int(np.nanargmax(v))
    return {"districts": districts, "duration": duration, "t": t, "v": v, "dist": dist,
            "peak_t": float(t[pk]), "peak_v": float(v[pk]), "peak_recv": int(dist[pk]),
            "horizon_day": float((t[-1] - duration) / 24.0)}


