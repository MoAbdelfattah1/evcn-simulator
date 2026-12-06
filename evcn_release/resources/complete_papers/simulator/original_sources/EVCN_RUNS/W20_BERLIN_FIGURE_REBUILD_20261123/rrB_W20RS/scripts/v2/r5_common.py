"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

import numpy as np
import pandas as pd

import evcnfig as E
import dash
import R5_common as V1  # geometry only (area_polys, centroids, distance_to_dark)

CACHE = E.CACHE
SEEDS = [42, 100042, 200042]
DARK = list(E.B_DARK)
c0 = dash.cached("BE__koep_het__s42")["outage"]
S, END = float(c0["start"]), float(c0["end"])          # 14.167, 45.367 h since Monday 00:00
DUR = END - S

WINDOWS = {
    "out": (S, END), "after": (END, END + 24),
    "s1": (S, S + 4), "s2": (S + 4, S + 12), "s3": (S + 12, S + 24), "s4": (S + 24, END),
    "s5": (END, END + 6), "s6": (END + 6, END + 18),
}


def run(tag, seed):
    return f"BE__{tag}__s{seed}"


def normal_of(r):
    return E.berlin_normal_of(r)


# ---------------------------------------------------------------- caches
def _area_rows(r):
    c = dash.cached(r)
    D = c["districts"]
    rows = []
    for d, v in D.items():
        for w, (a, b) in WINDOWS.items():
            m = (v["t"] > a) & (v["t"] <= b)
            n = v["n"][m].astype(float)
            rc, r0 = v["rconn"][m].astype(float), v["rconn_n"][m].astype(float)
            ok = np.isfinite(rc) & np.isfinite(r0)
            Sx = np.nansum((rc * n)[ok]) / 6
            S0 = np.nansum((r0 * n)[ok]) / 6
            N = n[ok].sum() / 6
            wt, wt0 = v["wt"][m].astype(float), v["wt_n"][m].astype(float)
            okw = np.isfinite(wt) & np.isfinite(wt0)
            dwt = ((wt - wt0) * n)[okw].sum() / n[okw].sum() if okw.any() and n[okw].sum() > 0 else np.nan
            wto = (wt * n)[okw].sum() / n[okw].sum() if okw.any() and n[okw].sum() > 0 else np.nan
            mu = (v["t_uf"] >= a) & (v["t_uf"] < b)
            ufi = v["uf_inc"][mu]
            rows.append(dict(run=r, area=d, win=w, N=N, S=Sx, S0=S0,
                             drconn=(Sx - S0) / N if N > 0 else np.nan, failed=S0 - Sx,
                             dwt=dwt, wt=wto, peak_dwt=float(np.nanmax(wt - wt0)) if okw.any() else np.nan,
                             peak_uf_inc=float(np.nanmax(ufi)) if np.isfinite(ufi).any() else np.nan,
                             uf_o=float(np.nanmean(v["uf"][mu])), uf_n=float(np.nanmean(v["uf_n"][mu]))))
    return rows


def supplied_line(run):
    """Dashboard city line restricted to the districts (areas) that keep power: requests of all receiving districts
    pooled in each 60-min window before the ratio, against the pooled normal profile (same day type and 10-min slot),
    shown when at least 10 requests back the window. Same logic as the published city line (dash.py, district 0).
    Returns t (h since the outage began) and the R_Conn change."""
    normal = dash.normal_of(run)
    r = dash.prepare(run)
    _, prof = dash.normal_profile(normal)
    dark = set(r["outage"]["districts"])
    recv = [d for d in r["win"] if d != 0 and d not in dark]
    rN = sum(r["win"][d]["rN"] for d in recv)
    rS = sum(r["win"][d]["rS"] for d in recv)
    P = sum(prof[d][["N", "S"]] for d in recv)
    dts = np.array([r["day_type"].get(int(x), "weekday") for x in r["grid_day"]])
    key = pd.MultiIndex.from_arrays([dts, r["slot"]])
    P = P.reindex(key).fillna(0.0)
    dr = dash.ratio(rS, rN) - dash.ratio(P.S.to_numpy(), P.N.to_numpy())
    t = r["grid"] - r["outage"]["start"]
    dash.prepare.cache_clear()
    dash.normal_profile.cache_clear()
    return t.astype(np.float32), dr.astype(np.float32)


# ---------------------------------------------------------------- geometry
POLYS = V1.area_polys()


def neighbours(tol=0.08):
    """Areas that share a boundary with the area without supply (vertices closer than tol km)."""
    dark = np.vstack([r for d in DARK for r in POLYS[d]])
    nb = []
    for d, rs in POLYS.items():
        if d in DARK:
            continue
        v = np.vstack(rs)
        dd = np.min(np.hypot(v[:, None, 0] - dark[None, :, 0], v[:, None, 1] - dark[None, :, 1]), axis=1)
        if (dd < tol).sum() >= 2:
            nb.append(d)
    return sorted(nb)


NEIGH = neighbours()


