"""v25_data.py (v25 outage table options, 29 Oct 2026, PROPOSAL; read only, no simulation).

Per location change series (outage run minus the matched normal run of the same seed) for the six district case and the
Berlin case, with the definitions of the existing previews, and both table statistics:
  (i)  mean of max: per seed the worst value over the window and over the locations of the row; mean over 10 seeds;
  (ii) peak of the mean line (Figure 8 rule): per seed and step the worst location of the row; mean over the 10 seeds per
       step; peak (lowest for reliability) over the window.

Six district case (D4 dark from hour 60 to 91; window = step starts 60 to 139, i.e. [0, 79) h since onset):
  UF increase      figures_v9/outage_six/data/out6_data.pkl, C[resp]["uf_inc"] (already the increase over the matched
                   normal run, %), half hour grid tu (hours since onset) = the Figure 8 UF data and table_v2 source.
  Reliability      figures_v21_outage_v11/data/od_data_six.pkl, variant 2: rS / rN outage minus rS / rN normal per step.
  Waiting          same file, agreed waiting: wS / wN (no EV = 0), outage minus normal.
  NVD_delta, TLR   figures_v24_grid_preview/data/grid_series.pkl (aggregated_metrics.csv), outage minus normal.
  This is the code of scripts/v24_grid_preview/table_v2.py (per district), extended by the location envelope.

Berlin (Koepenick, 6 planning areas dark from day 3 14:10 = hour 62.17 for 31.2 h; window [0, 79.2) h since onset):
  UF increase      per area: figures_v23_berlin_options/data/bo_data.pkl (dashboard uf_inc per area, the v9 UF source);
                   pooled group: figures_v9/outage_berlin/data/outB_curves_all.pkl (port weighted group uf_inc, the
                   Figure 9 ring / rest line, outB_common.stack).
  Reliability      figures_v21_outage_v11/data/od_data_berlin.pkl per area (variant 2); pooled group = sums over the
                   areas before the ratio (outB_v11.rel_curves, the Figure 9 rule).
  Waiting          same file (agreed waiting); pooled group = sum wS / sum wN (outB_v11.wait_curves), minus the pooled
                   normal value of the same seed.
  NVD_delta, TLR   aggregated_metrics.csv.gz of the BE runs (data/berlin_partE1_view/runs), per area, rows with
                   nvd_valid / tlr_valid False set to NaN; a pooled group value is not defined, so the group rows use
                   the highest area (marked in the notes).
Output: tables_v25_outage_options/data/v25_long.csv (every cell, both statistics, peak time and location),
        v25_perseed.csv (per seed worst value, time, location), berlin_grid.pkl (cache), v25_series.pkl (cache).
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("<original_home>/EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123/six_district/rr_W20RS")
OUT = ROOT / "tables_v25_outage_options/data"
BV = ROOT / "data/berlin_partE1_view/runs"
sys.path.insert(0, str(ROOT / "scripts/v22_final"))
SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
RNAME = {"none": "Routine behaviour", "het": "Mixed response", "uniform": "Precautionary response"}
IND = ["uf", "rel", "wt", "nvd", "tlr"]
SIX_ON, BE_ON = 60.0, 62.0 + 10.0 / 60.0
SIX_WIN, BE_WIN = 79.0, 31.2 + 48.0
BE_TAG = {"none": "koep_none", "het": "koep_het", "uniform": "koep_uniform", "normal": "normal"}
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]


def clock(abs_h):
    m = int(round(abs_h * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def ratio(S, N):
    with np.errstate(all="ignore"):
        return np.where(N > 0, S / np.maximum(N, 1e-12), np.nan)


def wf(S, N):
    return np.where(N > 0, S / np.maximum(N, 1), 0.0)


# ---------------------------------------------------------------------------------------------- six district case
def six_series():
    """dict ind -> resp -> (t since onset (step start), X seeds x 6 districts x T, n requests or None)."""
    D = pickle.loads((ROOT / "figures_v9/outage_six/data/out6_data.pkl").read_bytes())
    OD = pickle.loads((ROOT / "figures_v21_outage_v11/data/od_data_six.pkl").read_bytes())
    G = pickle.loads((ROOT / "figures_v24_grid_preview/data/grid_series.pkl").read_bytes())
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


# ---------------------------------------------------------------------------------------------- Berlin case
def berlin_grid():
    f = OUT / "berlin_grid.pkl"
    if f.exists():
        return pickle.loads(f.read_bytes())
    H = np.arange(0.0, 240.0, 0.5)
    cols = ["day", "district_id", "time_bin", "nvd_delta", "tlr", "nvd_valid", "tlr_valid", "total_load_mw",
            "energized_fraction"]
    out = {}
    for k, tg in BE_TAG.items():
        A = {m: np.full((len(SEEDS), 58, len(H)), np.nan) for m in ("nvd_delta", "tlr", "total_load_mw", "energized_fraction")}
        for i, s in enumerate(SEEDS):
            d = pd.read_csv(BV / f"BE__{tg}__s{s}" / "aggregated_metrics.csv.gz", usecols=cols)
            d = d[d.district_id > 0]
            h = (d.day - 1) * 24 + d.time_bin / 2.0
            d.loc[~d.nvd_valid.astype(bool), "nvd_delta"] = np.nan
            d.loc[~d.tlr_valid.astype(bool), "tlr"] = np.nan
            idx = np.round(h.values * 2).astype(int)
            ok = idx < len(H)
            for m in A:
                A[m][i, d.district_id.values[ok] - 1, idx[ok]] = d[m].values[ok]
        out[k] = A
        print("grid", k, flush=True)
    D = dict(h=H, data=out)
    f.write_bytes(pickle.dumps(D))
    return D


def berlin_series():
    """per area (index 0..57 = area 1..58) series and pooled group series."""
    import outB_data as BD   # read only (RING, REST, RECV; curves cache)
    OD = pickle.loads((ROOT / "figures_v21_outage_v11/data/od_data_berlin.pkl").read_bytes())
    BO = pickle.loads((ROOT / "figures_v23_berlin_options/data/bo_data.pkl").read_bytes())
    G = berlin_grid()
    CV = BD.curves()
    ts, gh = OD["steps"], G["h"] - BE_ON
    res = lambda t, s: OD["data"][f"BE__{BE_TAG[t]}__s{s}"]["res"]  # noqa: E731
    A = list(range(1, 59))
    groups = {"ring": BD.RING, "rest": BD.REST, "recv": BD.RECV}
    area = {k: {} for k in IND}
    pool = {g: {k: {} for k in IND} for g in groups}
    for r in RESP:
        t_uf = BO["data"][(r, SEEDS[0])]["t_uf"]
        U = np.full((len(SEEDS), 58, len(t_uf)), np.nan)
        for i, s in enumerate(SEEDS):
            x = BO["data"][(r, s)]
            assert np.allclose(x["t_uf"], t_uf)
            for a in A:
                if a in x["uf"]:
                    U[i, a - 1] = x["uf"][a]["uf_inc"]
        area["uf"][r] = (t_uf, U, None)
        R, W, N, NW = [], [], [], []
        for s in SEEDS:
            o, n = res(r, s), res("normal", s)
            R.append([ratio(o[a]["rS"], o[a]["rN"]) - ratio(n[a]["rS"], n[a]["rN"]) for a in A])
            W.append([wf(o[a]["wS"], o[a]["wN"]) - wf(n[a]["wS"], n[a]["wN"]) for a in A])
            N.append([o[a]["rN"] for a in A])
            NW.append([o[a]["wN"] for a in A])
        area["rel"][r] = (ts, np.array(R), np.array(N))
        area["wt"][r] = (ts, np.array(W), np.array(NW))
        # check only (numbers page): the same per area series, steps with fewer than 10 requests (reliability) or
        # 10 EVs (waiting) in the outage run left out (the dashboard minimum MIN_EP = 10)
        area["rel10"] = area.get("rel10", {}); area["wt10"] = area.get("wt10", {})
        area["rel10"][r] = (ts, np.where(np.array(N) >= 10, np.array(R), np.nan), np.array(N))
        area["wt10"][r] = (ts, np.where(np.array(NW) >= 10, np.array(W), np.nan), np.array(NW))
        for k, m in (("nvd", "nvd_delta"), ("tlr", "tlr")):
            area[k][r] = (gh, G["data"][r][m] - G["data"]["normal"][m], None)
        for g, ar in groups.items():
            gs = lambda t, s, key: sum(res(t, s)[a][key] for a in ar)  # noqa: E731
            pr, pw, pn = [], [], []
            for s in SEEDS:
                pr.append(ratio(gs(r, s, "rS"), gs(r, s, "rN")) - ratio(gs("normal", s, "rS"), gs("normal", s, "rN")))
                pw.append(wf(gs(r, s, "wS"), gs(r, s, "wN")) - wf(gs("normal", s, "wS"), gs("normal", s, "wN")))
                pn.append(gs(r, s, "rN"))
            pool[g]["rel"][r] = (ts, np.array(pr)[:, None, :], np.array(pn)[:, None, :])
            pool[g]["wt"][r] = (ts, np.array(pw)[:, None, :],
                                np.array([gs(r, s, "wN") for s in SEEDS])[:, None, :])
            tg = np.asarray(CV[r][SEEDS[0]][g]["t_uf"], float)
            pool[g]["uf"][r] = (tg, np.array([CV[r][s][g]["uf_inc"] for s in SEEDS], float)[:, None, :], None)
            for k in ("nvd", "tlr"):   # no pooled grid value: highest area of the group
                t, X, _ = area[k][r]
                with np.errstate(all="ignore"):
                    pool[g][k][r] = (t, np.nanmax(X[:, [a - 1 for a in ar], :], 1)[:, None, :], None)
    return area, pool, groups


# ---------------------------------------------------------------------------------------------- statistics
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


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, pers = [], []
    six = six_series()
    LD = {d: f"D{d}" for d in range(1, 7)}
    six_rows = {"six_all": [1, 2, 3, 5, 6], **{f"six_D{d}": [d] for d in (1, 2, 3, 5, 6)}}
    for rk, ds in six_rows.items():
        for k in IND:
            for r in RESP:
                t, X, N = six[k][r]
                S = stats(t, X, [(LD[d], d - 1) for d in ds], k, SIX_WIN, False, N)
                rows.append(dict(case="six", row=rk, ind=k, resp=r, **{a: b for a, b in S.items() if a not in ("perseed", "mline", "tw")},
                                 clock=clock(SIX_ON + S["t_peakmean"])))
                for p in S["perseed"]:
                    pers.append(dict(case="six", row=rk, ind=k, resp=r, **p, clock=clock(SIX_ON + p["t"])))
    area, pool, groups = berlin_series()
    be_rows = {"be_recv": groups["recv"], "be_ring": groups["ring"], "be_rest": groups["rest"]}
    for rk, ar in be_rows.items():
        for k in IND + ["rel10", "wt10"]:
            al = k in ("uf", "nvd", "tlr")
            for r in RESP:
                t, X, N = area[k][r]
                S = stats(t, X, [(f"A{a}", a - 1) for a in ar], k, BE_WIN, al, N)
                rows.append(dict(case="berlin", row=rk, ind=k, resp=r, **{a: b for a, b in S.items() if a not in ("perseed", "mline", "tw")},
                                 clock=clock(BE_ON + S["t_peakmean"])))
                for p in S["perseed"]:
                    pers.append(dict(case="berlin", row=rk, ind=k, resp=r, **p, clock=clock(BE_ON + p["t"])))
    for g in groups:
        for k in IND:
            al = k in ("uf", "nvd", "tlr")
            for r in RESP:
                t, X, N = pool[g][k][r]
                S = stats(t, X, [(f"{g} pooled", 0)], k, BE_WIN, al, N)
                rows.append(dict(case="berlin", row=f"be_{g}_pool", ind=k, resp=r,
                                 **{a: b for a, b in S.items() if a not in ("perseed", "mline", "tw")},
                                 clock=clock(BE_ON + S["t_peakmean"])))
                for p in S["perseed"]:
                    pers.append(dict(case="berlin", row=f"be_{g}_pool", ind=k, resp=r, **p, clock=clock(BE_ON + p["t"])))
    L = pd.DataFrame(rows)
    P = pd.DataFrame(pers)
    L.to_csv(OUT / "v25_long.csv", index=False)
    P.to_csv(OUT / "v25_perseed.csv", index=False)
    pd.set_option("display.width", 250)
    print(L[["case", "row", "ind", "resp", "v_meanmax", "v_peakmean", "v_maxlocline", "clock", "loc_peakmean", "votes"]].to_string())
    return L, P


if __name__ == "__main__":
    main()
