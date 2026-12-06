"""(v21 copy, 29 Oct 2026: OUT redirected to figures_v21_outage_v11, v9 data read only)
v9 Berlin outage figures (group outage_berlin): data for Variants 1 to 3 and the headline table.

Engine dev44. Run families: Part E1 of BERLIN_PARTE_20261008 (Köpenick outage, six planning areas dark for 31.2 h from
Monday 14:10, present day fleet 65,719 EVs, responses none / heterogeneous / all respond, 10 random replications
s42, s100042 ... s900042) and their matched normal runs BE__normal__s<seed>; read through the E1 view
data/berlin_partE1_view (scripts/v4/make_partE1_view.py). Nothing is simulated; every source file is only read.

Method: the published dashboard method (scripts/v2/dash.py), unchanged. For a group of planning areas (ring of 13
areas next to the dark area, rest of the city = 39 other areas that keep power, all 52 areas that keep power, ring
sectors) the charging requests of the group are pooled in each 60 min window (10 min grid) before the ratio, against
the pooled normal profile of the matched normal run (same day type and 10 min slot), exactly as
scripts/v2/r5_common.supplied_line does for all areas that keep power:
  dR_conn(t) = S(t)/N(t) - S0(t)/N0(t)      (shown when N >= 10)
  WT(t)      = waiting minutes summed / connected requests in the window, normal WT0 likewise
  UF increase(t) = max(0, 100 (UF_o - UF_n) / max(UF_n, 0.05)), UF port weighted over the group (city line rule),
                   UF_n = mean UF of the matched normal run per day type, half hour and area.
Time: hours since the outage onset (Monday 14:10 of the analysed week).

Per area values for the maps (dR_conn pooled over the outage, mean of 10 replications) and the per run headline values
come from the v5/v5.1 caches (data/cache/v5_E1_area.pkl, data/cache/v4_partE1_runs.pkl, built by
scripts/v5/f7_berlin_maps.py and scripts/v4/partE1_common.py); this module recomputes the ring, rest and all area
values from the episodes as an independent check (verify()).

Usage: python outB_data.py [none|het|uniform]   (one response per process; without argument: all, then verify)
Output: figures_v9/outage_berlin/data/outB_curves_<resp>.pkl, outB_verify.txt
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "v4"), str(HERE.parent / "v3"), str(HERE.parent / "v2"), str(HERE.parent)]

import numpy as np
import pandas as pd

import partE1_common as P1  # routes dash lookups to the E1 view and its cache (must come before r5_common)
import dash
import r5_common as C

RR = HERE.parents[1]
OUT = RR / "figures_v22_final"                  # v22 copy: figures written here only
DATA = RR / "figures_v9/outage_berlin/data"      # read only (curves and run table of v9); never written by v21
DATA_V21 = OUT / "data"
V21DATA = RR / "figures_v21_outage_v11/data"     # read only
SEEDS = P1.SEEDS
RESP = ("none", "het", "uniform")
DARK = list(C.DARK)
RING = list(C.NEIGH)
ALLA = sorted(C.POLYS)                     # 58 planning areas
RECV = [a for a in ALLA if a not in DARK]  # 52 areas that keep power
REST = [a for a in RECV if a not in RING]  # 39 areas
# ring sectors seen from Köpenick (angle of the area centre from the centre of the dark area)
SECTORS = {"sw": [1, 3], "w": [4, 17, 19], "nw": [39, 41, 43, 45, 46], "n": [47, 49, 50]}
GROUPS = {"ring": RING, "rest": REST, "recv": RECV, **SECTORS}
assert sorted(sum(SECTORS.values(), [])) == sorted(RING)
assert len(RING) == 13 and len(REST) == 39 and len(RECV) == 52


def run(resp, seed):
    return f"BE__koep_{resp}__s{seed}"


def group_curves(r: str) -> dict:
    normal = dash.normal_of(r)
    p = dash.prepare(r)
    ufp, prof = dash.normal_profile(normal)
    s0 = p["outage"]["start"]
    dts = np.array([p["day_type"].get(int(x), "weekday") for x in p["grid_day"]])
    key = pd.MultiIndex.from_arrays([dts, p["slot"]])
    a = p["agg"]
    a = a[a.district_id != 0].copy()
    u = ufp.rename("ufn").reset_index()
    a = a.merge(u, on=["day_type", "time_bin", "district_id"], how="left")
    out = {"t": (p["grid"] - s0).astype(np.float32)}
    for g, ds in GROUPS.items():
        w = {k: sum(p["win"][d][k] for d in ds) for k in ("rN", "rS", "wN", "wS")}
        P = sum(prof[d][["N", "S", "wN", "wS"]] for d in ds).reindex(key).fillna(0.0)
        dr = dash.ratio(w["rS"], w["rN"]) - dash.ratio(P.S.to_numpy(), P.N.to_numpy())
        wt = dash.ratio(w["wS"], w["wN"])
        wt0 = dash.ratio(P.wS.to_numpy(), P.wN.to_numpy())
        # per area normal reference, pooled requests: expected first attempt successes of the group's requests at each
        # area's own normal share (composition safe, no 10 request filter per area; shown when >= 10 requests)
        Sm = np.zeros(len(key)); Em = np.zeros(len(key)); Nm = np.zeros(len(key))
        for d in ds:
            Pd = prof[d][["N", "S"]].reindex(key).fillna(0.0)
            r0d = np.where(Pd.N.to_numpy() > 0, Pd.S.to_numpy() / np.maximum(Pd.N.to_numpy(), 1e-12), np.nan)
            okd = np.isfinite(r0d)
            Sm += np.where(okd, p["win"][d]["rS"], 0.0)
            Em += np.where(okd, p["win"][d]["rN"] * np.nan_to_num(r0d), 0.0)
            Nm += np.where(okd, p["win"][d]["rN"], 0.0)
        drm = np.where(Nm >= dash.MIN_EP, (Sm - Em) / np.maximum(Nm, 1e-12), np.nan)
        x = a[a.district_id.isin(ds)]
        ok = x.uf_ok.notna()
        x = x.assign(po=x.num_chargers.where(ok, 0.0), uo=(x.uf_ok * x.num_chargers).where(ok, 0.0),
                     un=(x.ufn * x.num_chargers).where(ok, 0.0))
        gg = x.groupby("t")[["po", "uo", "un"]].sum()
        ufo, ufn = gg.uo / gg.po.where(gg.po > 0), gg.un / gg.po.where(gg.po > 0)
        inc = np.maximum(0.0, 100 * (ufo - ufn) / np.maximum(ufn, dash.UF_FLOOR))
        out[g] = dict(n=w["rN"].astype(np.float32), S=w["rS"].astype(np.float32), n0=P.N.to_numpy(np.float32),
                      S0=P.S.to_numpy(np.float32), drconn=dr.astype(np.float32), drconn_mix=drm.astype(np.float32),
                      S_mix=Sm.astype(np.float32), E_mix=Em.astype(np.float32), n_mix=Nm.astype(np.float32), wt=wt.astype(np.float32),
                      wt0=wt0.astype(np.float32), t_uf=(gg.index.to_numpy() - s0).astype(np.float32),
                      uf=ufo.to_numpy(np.float32), uf_n=ufn.to_numpy(np.float32), uf_inc=inc.to_numpy(np.float32))
    dash.prepare.cache_clear()
    return out


def build(resp):
    f = DATA / f"outB_curves_{resp}.pkl"
    if f.exists():
        return pd.read_pickle(f)
    res = {}
    for s in SEEDS:
        res[s] = group_curves(run(resp, s))
        print(resp, s, flush=True)
    pd.to_pickle(res, f)
    return res


def aw_curves(r: str) -> dict:
    """Request weighted mean of the per area dashboard curves (data/cache/dash_partE1): for each group and 10 min point,
    dR_conn = sum_d n_d dR_d / sum_d n_d and WT = sum_d n_d WT_d / sum_d n_d over the areas with a value (>= 10
    requests in the 60 min window). Integrated over the outage this gives exactly the pooled per area values of
    Table 7 (ring -0.297 etc.), so the lines, the maps and the table share one definition."""
    c = P1.P.cached(r)
    D = c["districts"]
    s0 = c["outage"]["start"]
    out = {"t": (D[1]["t"] - s0).astype(np.float32)}
    for g, ds in GROUPS.items():
        n = np.array([D[d]["n"] for d in ds], float)
        dr = np.array([D[d]["drconn"] for d in ds], float)
        wt = np.array([D[d]["wt"] for d in ds], float)
        wt0 = np.array([D[d]["wt_n"] for d in ds], float)
        ok = np.isfinite(dr)
        okw = np.isfinite(wt) & np.isfinite(wt0)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[g] = dict(n=np.where(ok, n, 0).sum(0).astype(np.float32),
                          drconn=(np.where(ok, n * dr, 0).sum(0) / np.where(ok, n, 0).sum(0)).astype(np.float32),
                          wt=(np.where(okw, n * wt, 0).sum(0) / np.where(okw, n, 0).sum(0)).astype(np.float32),
                          wt0=(np.where(okw, n * wt0, 0).sum(0) / np.where(okw, n, 0).sum(0)).astype(np.float32))
    return out


def curves():
    """Per response and seed: group curves. drconn, wt, wt0 are the request weighted per area dashboard values
    (aw_curves); uf_inc is the port weighted group UF increase (group_curves); the pooled first variants of dR_conn and
    WT are kept as drconn_pool, wt_pool, wt0_pool (published city line logic, scripts/v2/r5_common.supplied_line)."""
    f = DATA / "outB_curves_all.pkl"
    if f.exists():
        return pd.read_pickle(f)
    res = {}
    for k in RESP:
        b = build(k)
        res[k] = {}
        for s in SEEDS:
            a = aw_curves(run(k, s))
            assert np.allclose(a["t"], b[s]["t"])
            d = {"t": b[s]["t"]}
            for g in GROUPS:
                x = dict(b[s][g])
                x["drconn_pool"], x["wt_pool"], x["wt0_pool"] = x["drconn"], x["wt"], x["wt0"]
                x["drconn"], x["wt"], x["wt0"], x["n_aw"] = a[g]["drconn"], a[g]["wt"], a[g]["wt0"], a[g]["n"]
                d[g] = x
            res[k][s] = d
    pd.to_pickle(res, f)
    return res


# --------------------------------------------------------------------------------------------- per run numbers
def area_table():
    """v5 per area table (dashboard dR_conn per area and window, 30 runs); data/cache/v5_E1_area.pkl."""
    t = pd.read_pickle(RR / "data/cache/v5_E1_area.pkl")
    t["resp"] = t.tag.str.replace("koep_", "", regex=False)
    return t


def area_means(resp, win="out"):
    t = area_table()
    t = t[(t.resp == resp) & (t.win == win) & t.area.isin(RECV)]
    assert t.seed.nunique() == 10
    return t.groupby("area").drconn.mean()


def per_seed_area(resp, win="out"):
    t = area_table()
    t = t[(t.resp == resp) & (t.win == win) & t.area.isin(RECV)]
    return t.pivot_table(index="seed", columns="area", values="drconn")


def run_table():
    """v4 per run table (30 runs) plus the pooled waiting and UF peaks of the ring and the rest of the city from the
    group curves (window onset to 24 h after restoration, as the worst area peaks of Table 7)."""
    rt = P1.run_table().copy()
    cv = curves()
    dur = 31.2
    add = []
    for _, r in rt.iterrows():
        c = cv[r.resp][int(r.seed)]
        t = c["t"]
        m = (t > 0) & (t <= dur + 24)
        row = {}
        for g in ("ring", "rest", "recv"):
            x = c[g]
            row[f"{g}_peak_dwt"] = float(np.nanmax((x["wt_pool"] - x["wt0_pool"])[m]))   # pooled first, as plotted
            mu = (x["t_uf"] >= 0) & (x["t_uf"] < dur + 24)
            row[f"{g}_peak_uf_inc"] = float(np.nanmax(x["uf_inc"][mu]))
            mo = (t > 0) & (t <= dur)
            r0 = dash.ratio(x["S0"], x["n0"])
            k = mo & np.isfinite(x["drconn_pool"]) & np.isfinite(r0)
            row[f"{g}_drconn_out_pool"] = float((x["S"][k].sum() - (x["n"][k] * r0[k]).sum()) / x["n"][k].sum())
            k = mo & np.isfinite(x["drconn_mix"])
            row[f"{g}_drconn_out_mix"] = float((x["S_mix"][k].sum() - x["E_mix"][k].sum()) / x["n_mix"][k].sum())
            k = mo & np.isfinite(x["drconn"])
            row[f"{g}_drconn_out_curve"] = float((x["n_aw"][k] * x["drconn"][k]).sum() / x["n_aw"][k].sum())
        add.append(row)
    rt = pd.concat([rt.reset_index(drop=True), pd.DataFrame(add)], axis=1)
    ps = {k: per_seed_area(k) for k in RESP}
    rt["worst_area_drconn_out"] = [float(ps[r.resp].loc[int(r.seed)].min()) for _, r in rt.iterrows()]
    rt["ring_n_below10"] = [int((ps[r.resp].loc[int(r.seed), RING] < -0.10).sum()) for _, r in rt.iterrows()]
    rt["rest_n_below10"] = [int((ps[r.resp].loc[int(r.seed), REST] < -0.10).sum()) for _, r in rt.iterrows()]
    none = rt[rt.resp == "none"].set_index("seed").pooled_drconn_out
    rt["share_added"] = [np.nan if r.resp == "none" else 100 * (r.pooled_drconn_out - none[int(r.seed)]) / r.pooled_drconn_out
                         for _, r in rt.iterrows()]
    return rt


def verify():
    lines = []
    L = lambda *a: lines.append(" ".join(str(x) for x in a))
    rt = run_table()
    old = P1.lines()
    cv = curves()
    # 1) all areas that keep power: our pooled group curve against the cached v4 line (supplied_line)
    dmax = 0.0
    for k in RESP:
        for s in SEEDS:
            t0, d0 = old[run(k, s)]
            d1 = cv[k][s]["recv"]["drconn_pool"]
            ok = np.isfinite(d0) & np.isfinite(d1)
            dmax = max(dmax, float(np.abs(d0[ok] - d1[ok]).max()))
    L("check 1: pooled first dR_conn curve of all areas that keep power vs cached v4 line (supplied_line), max abs diff", f"{dmax:.2e}")
    L("check 2: request weighted curves integrated over the outage reproduce the per area pooled values of Table 7 "
      "(compare *_drconn_out with *_drconn_out_curve below); *_drconn_out_pool = pooled first variant, for reference")
    # 2) targets of v5.1 Table 7 / v8 page 37 and 38
    for k in RESP:
        v = area_means(k)
        ring, rest = v[RING], v[REST]
        L(f"{k}: worst area {v.min():.3f} (area {v.idxmin()}), ring areas below -0.10: {(ring < -0.10).sum()} of 13, "
          f"rest of city: {(rest < -0.10).sum()} of 39")
    g = rt.groupby("resp")
    for col in ("pooled_drconn_out", "ring_drconn_out", "rest_drconn_out", "recv_drconn_out_curve",
                "recv_drconn_out_pool", "ring_drconn_out_pool", "rest_drconn_out_pool",
                "recv_drconn_out_mix", "ring_drconn_out_mix", "rest_drconn_out_mix",
                "ring_drconn_out_curve", "rest_drconn_out_curve", "worst_drconn_both", "worst_area_drconn_out",
                "peak_dwt_both", "peak_uf_inc_both", "ring_peak_dwt", "rest_peak_dwt", "recv_peak_dwt",
                "ring_peak_uf_inc", "rest_peak_uf_inc", "recv_peak_uf_inc",
                "extra_public_sessions_affected", "extra_public_sessions_unaffected", "stranded_both",
                "ring_n_below10", "rest_n_below10", "share_added"):
        L(col, " ".join(f"{k}: {g[col].mean()[k]:.4g} [{g[col].min()[k]:.4g}, {g[col].max()[k]:.4g}]" for k in RESP))
    for k in ("het", "uniform"):
        x = rt[rt.resp == k]
        n = rt[rt.resp == "none"]
        sh = 100 * (x.pooled_drconn_out.mean() - n.pooled_drconn_out.mean()) / x.pooled_drconn_out.mean()
        L(f"share of the loss over all areas with power that the response adds ({k}), ratio of means: {sh:.1f} %")
    for r in ("BE__koep_uniform__s500042", "BE__koep_none__s42"):
        c, o = dash.curves(r, dash.normal_of(r)), P1.P.cached(r)
        m = max(float(np.nanmax(np.abs(c["districts"][d]["drconn"] - o["districts"][d]["drconn"]), initial=0))
                for d in o["districts"])
        L(f"check 3: {r} dashboard curves recomputed from the episodes vs cache data/cache/dash_partE1, max abs diff {m:.1e}")
        dash.prepare.cache_clear()
    (DATA / "outB_verify.txt").write_text("\n".join(lines) + "\n")
    rt.to_csv(DATA / "outB_run_table.csv", index=False)
    print("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        build(sys.argv[1])
    else:
        curves()
        verify()
