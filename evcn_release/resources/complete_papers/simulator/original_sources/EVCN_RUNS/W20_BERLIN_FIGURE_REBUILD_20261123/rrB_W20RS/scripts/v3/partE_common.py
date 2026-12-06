"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import csv
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "v2"), str(HERE)]

import numpy as np
import pandas as pd

import dash
import summary
import evcnfig as E

RR = HERE.parents[1]
V = RR / "data/berlin_partE_view"
CACHE_E = RR / "data/cache/dash_partE"
OUT_CACHE = RR / "data/cache"
SEEDS = [42, 100042, 200042]
DARK = list(E.B_DARK)
DUR = 31.2

ROWS = list(csv.DictReader(open(V / "campaign/RUNS.csv")))
PARTE = {r["run"] for r in ROWS if r["priority"] != "0"}
NORMAL = {r["run"]: r["normal_run"] for r in ROWS if r["normal_run"]}

_run_dir, _episodes_file, _normal_of, _cached = dash.run_dir, dash.episodes_file, dash.normal_of, dash.cached


def run_dir(run: str) -> Path:
    return V / "runs" / run if run in PARTE else _run_dir(run)


def episodes_file(run: str) -> Path:
    return V / "results/episodes" / f"{run}.v2.csv.gz" if run in PARTE else _episodes_file(run)


def normal_of(run: str):
    return NORMAL.get(run) or _normal_of(run)


def cached(run: str) -> dict:
    if run not in PARTE:
        return _cached(run)
    f = CACHE_E / f"{run}.pkl"
    if f.exists():
        return pickle.loads(f.read_bytes())
    c = dash.curves(run, normal_of(run))
    CACHE_E.mkdir(parents=True, exist_ok=True)
    f.write_bytes(pickle.dumps(c))
    dash.prepare.cache_clear()
    return c


dash.run_dir, dash.episodes_file, dash.normal_of, dash.cached = run_dir, episodes_file, normal_of, cached

# ----------------------------------------------------------------------------------------------- run catalogue
RESP3 = ("none", "het", "uniform")
ONSETS = {"000": "00:00", "060": "06:00", "ref": "14:10", "180": "18:00"}  # display order is by clock time


def tag(resp: str, onset: str = "ref", media0: bool = False) -> str:
    if media0:
        return {"het": "koep_het_media000", "allprec": "koep_allprec_media000"}[resp]
    return f"koep_{resp}" if onset == "ref" else f"koep_{resp}_onset{onset}"


def run(t: str, seed: int) -> str:
    return f"BE__{t}__s{seed}"


def windows(c: dict) -> dict:
    s, e = c["outage"]["start"], c["outage"]["end"]
    return {"out": (s, e), "after": (e, e + 24.0), "both": (s, e + 24.0)}


# ----------------------------------------------------------------------------------------------- per area table
def _area_rows(r: str) -> list[dict]:
    """As v2 r5_common._area_rows, with the windows of the run's own onset."""
    c = cached(r)
    rows = []
    for d, v in c["districts"].items():
        for w, (a, b) in windows(c).items():
            m = (v["t"] > a) & (v["t"] <= b)
            n = v["n"][m].astype(float)
            rc, r0 = v["rconn"][m].astype(float), v["rconn_n"][m].astype(float)
            ok = np.isfinite(rc) & np.isfinite(r0)
            Sx, S0, N = np.nansum((rc * n)[ok]) / 6, np.nansum((r0 * n)[ok]) / 6, n[ok].sum() / 6
            wt, wt0 = v["wt"][m].astype(float), v["wt_n"][m].astype(float)
            okw = np.isfinite(wt) & np.isfinite(wt0)
            nw = n[okw].sum()
            rows.append(dict(run=r, area=d, win=w, N=N, S=Sx, S0=S0, drconn=(Sx - S0) / N if N > 0 else np.nan,
                             failed=S0 - Sx, dwt=((wt - wt0) * n)[okw].sum() / nw if nw > 0 else np.nan))
    return rows


def all_runs() -> list[str]:
    out = []
    for s in SEEDS:
        for resp in RESP3:
            for o in ONSETS:
                out.append(run(tag(resp, o), s))
        out += [run(tag("het", media0=True), s), run(tag("allprec", media0=True), s)]
    return out


def area_table() -> pd.DataFrame:
    f = OUT_CACHE / "v3_partE_area.pkl"
    if f.exists():
        return pd.read_pickle(f)
    t = pd.DataFrame([x for r in all_runs() for x in _area_rows(r)])
    t.to_pickle(f)
    return t


# ----------------------------------------------------------------------------------------------- per run table
def _pooled(rows: pd.DataFrame, areas) -> float:
    x = rows[rows.area.isin(areas)]
    return float((x.S.sum() - x.S0.sum()) / x.N.sum()) if x.N.sum() > 0 else np.nan


def run_table() -> pd.DataFrame:
    """One row per outage run: dashboard summary (summary.one: pooled R_Conn change in receiving areas, extra failed
    first attempts, peak waiting, worst 60 min value, back to normal), ring and rest pooled change, request weighted
    waiting increase in receiving areas, and the strandings and extra public sessions of analyse_berlin.py."""
    f = OUT_CACHE / "v3_partE_runs.pkl"
    if f.exists():
        return pd.read_pickle(f)
    import r5_common as C5  # geometry only: ring of neighbouring areas
    ring = list(C5.NEIGH)
    A = area_table()
    br = pd.read_csv(V / "results/berlin_results.csv").set_index("run")
    rows = []
    for r in all_runs():
        row = summary.one(r)
        a = A[(A.run == r) & (A.area != 0)]
        for w in ("out", "both"):
            aw = a[a.win == w]
            recv = [d for d in aw.area.unique() if d not in DARK]
            rest = [d for d in recv if d not in ring]
            row[f"ring_drconn_{w}"] = _pooled(aw, ring)
            row[f"rest_drconn_{w}"] = _pooled(aw, rest)
            rv = aw[aw.area.isin(recv) & aw.dwt.notna()]
            row[f"recv_dwt_{w}"] = float((rv.dwt * rv.N).sum() / rv.N.sum()) if rv.N.sum() > 0 else np.nan
        for k in ("extra_stranded_outage", "extra_stranded_next24h", "extra_public_sessions_unaffected",
                  "extra_public_sessions_affected", "share_extra_from_unaffected"):
            row[k] = br.loc[r, k]
        rows.append(row)
    t = pd.DataFrame(rows)
    p = t.run.str.extract(r"BE__koep_(?P<resp>[a-z]+)(?P<var>_\w+?)?__s(?P<seed>\d+)")
    t["resp"], t["seed"] = p.resp, p.seed.astype(int)
    t["variant"] = p["var"].fillna("").str.lstrip("_").replace({"": "ref"})
    t.to_pickle(f)
    return t


# ----------------------------------------------------------------------------------------------- time curves
def _line(r):
    import r5_common as C5
    t, dr = C5.supplied_line(r)
    return r, t, dr


def lines() -> dict:
    """Pooled change in R_Conn over the planning areas that keep supply, on the 10 min grid (v2 r5_common.supplied_line:
    requests pooled in each 60 min window before the ratio), time in hours since the run's own onset."""
    f = OUT_CACHE / "v3_partE_lines.pkl"
    if f.exists():
        return pd.read_pickle(f)
    out = {}
    for r in all_runs():  # sequential: a forked pool deadlocks on macOS after matplotlib and pandas are loaded
        _, t, dr = _line(r)
        out[r] = (t, dr)
    pd.to_pickle(out, f)
    return out
