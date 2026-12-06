"""Run-level summary numbers derived from the dashboard curves (dash.py), one row per outage run.

Windows: OUT = [onset, restoration); AFTER = [restoration, restoration + 24 h); BOTH = OUT + AFTER.
Receiving = districts (six-district case) or planning areas (Berlin) that keep supply; the Berlin city line (id 0)
and the dark districts are excluded from 'receiving' statistics.

Columns (suffix _out, _after or _both where stated):
  worst_drconn_*      lowest 60-min R_Conn change in any receiving district (dashboard curve)
  worst_district_*    district (area) where that lowest value occurs
  pooled_drconn_*     pooled R_Conn change over all receiving districts: sum of first-attempt successes over sum of
                      requests in the window (outage run) minus the same ratio of the matched normal profile
  hours_below_10_*    hours in which at least one receiving district has R_Conn change below -0.10
  peak_wt_*           highest 60-min mean waiting time in any receiving district [min]
  peak_dwt_*          highest 60-min waiting-time increase over the normal profile in any receiving district [min]
  peak_uf_inc_*       highest UF increase in any receiving district [%]
  extra_failed_*      extra failed first attempts in receiving districts: failed first attempts minus the number
                      expected at the normal profile's success share (window sums of the 60-min curves / 6)
  dark_drconn_out     pooled R_Conn change inside the dark districts during the outage
  back_normal_h       hours after restoration until every receiving district stays within +-0.05 of its normal
                      R_Conn for 3 h (NaN if never within the run)
Usage: python summary.py  -> data/cache/dash_summary.csv
"""
from pathlib import Path

import numpy as np
import pandas as pd

import dash

OUT = Path("<original_home>/EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123/rrB_W20RS/data/cache/dash_summary.csv")


def one(run):
    c = dash.cached(run)
    o = c["outage"]
    s, e = o["start"], o["end"]
    dark = set(o["districts"])
    D = c["districts"]
    recv = [d for d in D if d not in dark and d != 0]
    row = {"run": run}
    wins = {"out": (s, e), "after": (e, e + 24), "both": (s, e + 24)}
    for k, (a, b) in wins.items():
        worst, wd, hrs = np.inf, None, None
        S = N = S0 = 0.0
        pwt = pdwt = puf = -np.inf
        below = None
        for d in recv:
            v = D[d]
            m = (v["t"] > a) & (v["t"] <= b)
            dr = v["drconn"][m]
            if np.isfinite(dr).any() and np.nanmin(dr) < worst:
                worst, wd = float(np.nanmin(dr)), d
            # window sums of the 60-min curves: each request appears in 6 consecutive 10-min windows
            n = v["n"][m].astype(float)
            ok = np.isfinite(v["rconn"][m]) & np.isfinite(v["rconn_n"][m])
            S += np.nansum((v["rconn"][m] * n)[ok]) / 6
            N += n[ok].sum() / 6
            S0 += np.nansum((v["rconn_n"][m] * n)[ok]) / 6
            b10 = np.nan_to_num(dr, nan=0.0) < -0.10
            below = b10 if below is None else (below | b10)
            if np.isfinite(v["wt"][m]).any():
                pwt = max(pwt, float(np.nanmax(v["wt"][m])))
                pdwt = max(pdwt, float(np.nanmax(v["wt"][m] - v["wt_n"][m])))
            mu = (v["t_uf"] >= a) & (v["t_uf"] < b)
            if np.isfinite(v["uf_inc"][mu]).any():
                puf = max(puf, float(np.nanmax(v["uf_inc"][mu])))
        row[f"worst_drconn_{k}"] = worst if np.isfinite(worst) else np.nan
        row[f"worst_district_{k}"] = wd
        row[f"pooled_drconn_{k}"] = (S - S0) / N if N > 0 else np.nan
        row[f"extra_failed_{k}"] = S0 - S
        row[f"hours_below_10_{k}"] = float(below.sum() / 6) if below is not None else np.nan
        row[f"peak_wt_{k}"] = pwt if np.isfinite(pwt) else np.nan
        row[f"peak_dwt_{k}"] = pdwt if np.isfinite(pdwt) else np.nan
        row[f"peak_uf_inc_{k}"] = puf if np.isfinite(puf) else np.nan
    # dark districts during the outage
    S = N = S0 = 0.0
    for d in dark:
        if d not in D:
            continue
        v = D[d]
        m = (v["t"] > s) & (v["t"] <= e)
        n = v["n"][m].astype(float)
        r = np.nan_to_num(v["rconn"][m]); r0 = v["rconn_n"][m]
        ok = np.isfinite(r0)
        S += (r * n)[ok].sum() / 6; N += n[ok].sum() / 6; S0 += (r0 * n)[ok].sum() / 6
    row["dark_drconn_out"] = (S - S0) / N if N > 0 else np.nan
    # back to normal: all receiving districts within +-0.05 for 3 h after restoration
    t = D[recv[0]]["t"]
    after = t > e
    ok = np.ones(after.sum(), bool)
    for d in recv:
        dr = D[d]["drconn"][after]
        ok &= np.nan_to_num(np.abs(dr), nan=0.0) <= 0.05
    need = 18  # 3 h of 10-min points
    run_len = 0
    bt = np.nan
    ta = t[after]
    for i, flag in enumerate(ok):
        run_len = run_len + 1 if flag else 0
        if run_len >= need:
            bt = float(ta[i - need + 1] - e)
            break
    row["back_normal_h"] = bt
    return row


if __name__ == "__main__":
    runs = sorted(p.stem for p in dash.CACHE.glob("*.pkl"))
    rows = [one(r) for r in runs]
    pd.DataFrame(rows).to_csv(OUT, index=False)
    print(len(rows), "rows ->", OUT)
