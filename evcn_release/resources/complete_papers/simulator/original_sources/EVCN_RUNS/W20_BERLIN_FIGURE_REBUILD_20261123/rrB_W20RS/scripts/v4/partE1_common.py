"""Berlin Part E1 (ten random replications of the reference Köpenick case: 31.2 h outage from Monday 14:10, responses
none / heterogeneous / all respond): shared data for the v4 options.

Method: unchanged dashboard method of v2 (scripts/v2/dash.py, summary.py, r5_common.py) and the Part E helpers of v3
(scripts/v3/partE_common.py: windows, per area table, ring and rest of the city). This module only points the run lookup
to the E1 view (data/berlin_partE1_view, built by make_partE1_view.py and build_partE1_episodes.py). Every one of the 30
outage runs, the three reference seeds included, gets its curves recomputed from the view into data/cache/dash_partE1;
the v2 cache data/cache/dash is only read, by verify_partE1_pipeline.py.

Statistics over the ten seeds: mean, 95 % Student t interval (t with 9 degrees of freedom), lowest and highest seed;
paired differences per seed (heterogeneous minus none, all respond minus none) with the same interval.

Run directly to build all caches: python partE1_common.py
"""
from __future__ import annotations

import csv
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "v2"), str(HERE.parent / "v3"), str(HERE)]

import numpy as np
import pandas as pd
from scipy import stats

import partE_common as P  # patches dash.run_dir / episodes_file / normal_of / cached
import dash
import summary

RR = P.RR
V = RR / "data/berlin_partE1_view"
CACHE_E1 = RR / "data/cache/dash_partE1"
OUT_CACHE = RR / "data/cache"
FIG = RR / "figures_v4/E1_replications"
SEEDS = [42, 100042, 200042, 300042, 400042, 500042, 600042, 700042, 800042, 900042]
SEEDS_V2 = [42, 100042, 200042]
RESP = ("none", "het", "uniform")

ROWS = list(csv.DictReader(open(V / "campaign/RUNS.csv")))
E1 = {r["run"] for r in ROWS}
NORMAL = {r["run"]: r["normal_run"] for r in ROWS if r["normal_run"]}

# route every E1 run through the E1 view and its own cache (the v3 lookups stay in place for all other runs)
P.V, P.PARTE, P.NORMAL, P.CACHE_E = V, E1, NORMAL, CACHE_E1


def run(resp: str, seed: int) -> str:
    return f"BE__koep_{resp}__s{seed}"


def outage_runs() -> list[str]:
    return [run(k, s) for s in SEEDS for k in RESP]


def run_table() -> pd.DataFrame:
    """One row per outage run, columns as v3 partE_common.run_table (summary.one plus ring, rest, waiting, strandings,
    extra public sessions)."""
    f = OUT_CACHE / "v4_partE1_runs.pkl"
    if f.exists():
        return pd.read_pickle(f)
    import r5_common as C5
    ring = list(C5.NEIGH)
    br = pd.read_csv(V / "results/berlin_results.csv").set_index("run")
    rows = []
    for r in outage_runs():
        row = summary.one(r)
        a = pd.DataFrame(P._area_rows(r))
        a = a[a.area != 0]
        for w in ("out", "both"):
            aw = a[a.win == w]
            recv = [d for d in aw.area.unique() if d not in P.DARK]
            rest = [d for d in recv if d not in ring]
            row[f"ring_drconn_{w}"] = P._pooled(aw, ring)
            row[f"rest_drconn_{w}"] = P._pooled(aw, rest)
            row[f"ring_failed_{w}"] = float((aw[aw.area.isin(ring)].S0 - aw[aw.area.isin(ring)].S).sum())
            row[f"rest_failed_{w}"] = float((aw[aw.area.isin(rest)].S0 - aw[aw.area.isin(rest)].S).sum())
            rv = aw[aw.area.isin(recv) & aw.dwt.notna()]
            row[f"recv_dwt_{w}"] = float((rv.dwt * rv.N).sum() / rv.N.sum()) if rv.N.sum() > 0 else np.nan
        for k in ("extra_stranded_outage", "extra_stranded_next24h", "extra_public_sessions_unaffected",
                  "extra_public_sessions_affected", "share_extra_from_unaffected"):
            row[k] = br.loc[r, k]
        rows.append(row)
    t = pd.DataFrame(rows)
    p = t.run.str.extract(r"BE__koep_(?P<resp>[a-z]+)__s(?P<seed>\d+)")
    t["resp"], t["seed"] = p.resp, p.seed.astype(int)
    t["stranded_both"] = t.extra_stranded_outage + t.extra_stranded_next24h
    t.to_pickle(f)
    return t


def tci(v) -> tuple[float, float, float]:
    """Mean and 95 % Student t interval."""
    v = np.asarray(v, float)
    v = v[np.isfinite(v)]
    m = v.mean()
    if len(v) < 2:
        return m, np.nan, np.nan
    h = stats.t.ppf(0.975, len(v) - 1) * v.std(ddof=1) / np.sqrt(len(v))
    return m, m - h, m + h


def lines() -> dict:
    """Pooled change in R_Conn over the planning areas that keep supply (v2 r5_common.supplied_line), hours since onset."""
    f = OUT_CACHE / "v4_partE1_lines.pkl"
    if f.exists():
        return pd.read_pickle(f)
    out = {r: P._line(r)[1:] for r in outage_runs()}
    pd.to_pickle(out, f)
    return out


if __name__ == "__main__":
    for r in outage_runs():
        P.cached(r)
        print(r, flush=True)
    print(run_table().shape)
    print(len(lines()))
