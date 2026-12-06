"""Original isolated-area replay aggregation, retaining the AC-only Table3 rule."""
from __future__ import annotations
import numpy as np
import pandas as pd
SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
FAM = {"none": "d4_none", "het": "d4_het", "uniform": "d4_uniform", "normal": "normal"}
ON, WIN = 60.0, 79.0
UNITS = [1, 2, 3, 5, 6]
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]

def clock(h):
    m = int(round(h * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def arr(d, steps, H):
    """seeds-free: one run -> dict m -> 6 x T array; steps 'table3' validity rule or 'ac_only' / 'all'."""
    d = d.copy()
    d["h"] = (d.day - 1) * 24 + d.time_bin / 2.0
    ac = (d.power_flow_mode == "ac") & (d.base_power_flow_mode == "ac")
    if steps == "ac_only":
        d.loc[~(d.nvd_valid.astype(bool) & ac), "nvd_delta"] = np.nan
        d.loc[~(d.tlr_valid.astype(bool) & ac), "tlr"] = np.nan
    elif steps == "valid":       # grid_data.py rule exactly (stored validity flags only)
        d.loc[~d.nvd_valid.astype(bool), "nvd_delta"] = np.nan
        d.loc[~d.tlr_valid.astype(bool), "tlr"] = np.nan
    elif steps == "all":
        pass
    out = {}
    idx = np.round(d.h.values * 2).astype(int)
    ok = idx < len(H)
    for m in ("nvd_delta", "tlr"):
        A = np.full((6, len(H)), np.nan)
        A[d.district_id.values[ok] - 1, idx[ok]] = d[m].values[ok]
        out[m] = A
    return out


def table3(get, steps, H):
    """get(fam, seed) -> district frame. Returns dict ind -> resp -> result dict."""
    t = H - ON
    w = (t >= -1e-9) & (t < WIN - 1e-9)
    N = {s: arr(get("normal", s), "ac_only" if steps != "valid" else "valid", H) for s in SEEDS}
    out = {}
    for ind, m in (("nvd", "nvd_delta"), ("tlr", "tlr")):
        out[ind] = {}
        for r in RESP:
            X = np.array([arr(get(FAM[r], s), steps, H)[m] - N[s][m] for s in SEEDS])   # seeds x 6 x T
            Y = X[:, [u - 1 for u in UNITS], :][:, :, w]
            with np.errstate(all="ignore"):
                env = np.nanmax(Y, 1)
                mline = np.nanmean(env, 0)
                nseed = np.isfinite(env).sum(0)
            j = int(np.nanargmax(mline))
            loc_mean = np.nanmean(Y[:, :, j], 0)
            out[ind][r] = dict(value=float(mline[j]), t_after_onset=float(t[w][j]), clock=clock(ON + float(t[w][j])),
                               district=f"D{UNITS[int(np.nanargmax(loc_mean))]}",
                               seed_lo=float(np.nanmin(env[:, j])), seed_hi=float(np.nanmax(env[:, j])),
                               seeds_at_peak=int(nseed[j]), steps_with_lt10_seeds=int((nseed < 10).sum()),
                               steps_with_0_seeds=int((nseed == 0).sum()))
    return out
