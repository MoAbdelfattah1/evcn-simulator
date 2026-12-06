"""Original reported-mean arithmetic with explicit data objects replacing file paths.

The location envelope, mean, window and peak rules are preserved. This module
performs result analysis; it does not participate in a vehicle or grid simulation.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
IND = ["uf", "rel", "wt", "nvd", "tlr"]
SIX_ON, SIX_WIN = 60.0, 79.0
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]

def clock(abs_h):
    m = int(round(abs_h * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def ratio(S, N):
    with np.errstate(all="ignore"):
        return np.where(N > 0, S / np.maximum(N, 1e-12), np.nan)


def wf(S, N):
    return np.where(N > 0, S / np.maximum(N, 1), 0.0)


def window(t, win, aligned):
    """aligned: series on the clock half hour grid whose step may straddle the onset (Berlin UF and grid)."""
    t = np.asarray(t, float)
    return ((t > -0.5 + 1e-9) if aligned else (t >= -1e-9)) & (t < win - 1e-9)


def stats(t, X, locs, ind, win, aligned, Nreq=None):
    """X seeds x L x T (L indexes locations as given by locs: list of (label, column index))."""
    ind = ind[:3] if ind.startswith("rel") else ind
    worst = np.nanmin if ind == "rel" else np.nanmax
    argw = np.nanargmin if ind == "rel" else np.nanargmax
    w = window(t, win, aligned)
    cols = [c for _, c in locs]
    Y = X[:, cols, :][:, :, w]                       # seeds x L x Tw
    tw = np.asarray(t, float)[w]
    fill = np.inf if ind == "rel" else -np.inf
    Yf = np.where(np.isfinite(Y), Y, fill)
    per = []
    for i in range(Y.shape[0]):
        if not np.isfinite(Y[i]).any():
            continue
        flat = np.argmin(Yf[i]) if ind == "rel" else np.argmax(Yf[i])
        l, j = np.unravel_index(flat, Yf[i].shape)
        n = None if Nreq is None else float(Nreq[i, cols[l], np.where(w)[0][j]])
        per.append(dict(seed=SEEDS[i], value=float(Y[i, l, j]), t=float(tw[j]), loc=locs[l][0], n_req=n))
    v1 = float(np.mean([p["value"] for p in per]))
    with np.errstate(all="ignore"):
        env = worst(Y, 1)                               # seeds x Tw
        mline = np.nanmean(env, 0)
    j = int(argw(mline))
    loc_mean = np.nanmean(Y[:, :, j], 0)               # per location mean at the peak step
    l2 = int(argw(loc_mean))
    votes = pd.Series([locs[int(argw(np.where(np.isfinite(Y[i, :, j]), Y[i, :, j], fill)))][0]
                       for i in range(Y.shape[0]) if np.isfinite(Y[i, :, j]).any()]).value_counts()
    # largest location mean line (max over locations of the per location peak of the mean line)
    with np.errstate(all="ignore"):
        lm = np.nanmean(Y, 0)                           # L x Tw
    lpk = np.array([worst(lm[k]) if np.isfinite(lm[k]).any() else np.nan for k in range(len(locs))])
    k3 = int(argw(np.where(np.isfinite(lpk), lpk, fill)))
    return dict(v_meanmax=v1, v_peakmean=float(mline[j]), t_peakmean=float(tw[j]), loc_peakmean=locs[l2][0],
                votes=", ".join(f"{a} x{b}" for a, b in votes.items()), v_maxlocline=float(lpk[k3]),
                loc_maxlocline=locs[k3][0], perseed=per, mline=mline, tw=tw)


def six_series(D, OD, G):
    """Original series calculation; D, OD and G are supplied analysis stages."""
    ts, gh = OD["steps"], G["h"] - SIX_ON
    tag = {"none": "d4_none", "het": "d4_het", "uniform": "d4_uniform", "normal": "normal"}
    res = lambda t, s: OD["data"][f"R__{tag[t]}__s{s}"]["res"]  # noqa: E731
    out = {k: {} for k in IND}
    for r in RESP:
        out["uf"][r] = (D["tu"], D["C"][r]["uf_inc"].astype(float), None)
        R, W, N, NW = [], [], [], []
        for s in SEEDS:
            o, n = res(r, s), res("normal", s)
            R.append([ratio(o[d]["rS"], o[d]["rN"]) - ratio(n[d]["rS"], n[d]["rN"]) for d in range(1, 7)])
            W.append([wf(o[d]["wS"], o[d]["wN"]) - wf(n[d]["wS"], n[d]["wN"]) for d in range(1, 7)])
            N.append([o[d]["rN"] for d in range(1, 7)])
            NW.append([o[d]["wN"] for d in range(1, 7)])
        out["rel"][r] = (ts, np.array(R), np.array(N))
        out["wt"][r] = (ts, np.array(W), np.array(NW))
        for k, m in (("nvd", "nvd_delta"), ("tlr", "tlr")):
            out[k][r] = (gh, G["data"][r][m] - G["data"]["normal"][m], None)
    return out


def fmt(v, nd, tex=True):
    s = f"{abs(v):,.{nd}f}"
    if float(s.replace(",", "")) == 0:
        return "--"
    return ("+" if v > 0 else ("$-$" if tex else "−")) + s
