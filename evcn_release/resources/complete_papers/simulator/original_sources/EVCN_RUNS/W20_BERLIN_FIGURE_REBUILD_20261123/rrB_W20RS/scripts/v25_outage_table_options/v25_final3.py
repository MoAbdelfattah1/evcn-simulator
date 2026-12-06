"""v25_final3.py: Berlin part of TABLE_OUTAGE_FINAL_v3 with the rule
of the six district part (Figure 8 rule): peak of the mean line of the change from the matched normal run in a 30 minute
step, window from the outage onset to 48 h after power returns (steps starting in [0, 79.2) h after onset; clock half
hour series: steps starting after onset minus 0.5 h, i.e. including the step that holds the onset), over the ring of 13
planning areas around Koepenick pooled as one group:
  reliability: per seed and step sum rS / sum rN over the ring areas (od_data_berlin.pkl, variant 2), minus the same for
      the matched normal run (outB_v11.rel_curves rule);
  waiting: per seed and step sum wS / sum wN (no EV = 0), minus the matched normal run (outB_v11.wait_curves rule);
  UF increase: the port weighted ring uf_inc of figures_v9/outage_berlin/data/outB_curves_all.pkl (the Figure 9 ring line,
      outB_common.stack; increase over the matched normal run's profile, as the six district dashboard UF);
  NVD_delta, TLR: per seed and step mean over the 13 ring areas (aggregated_metrics, cache data/berlin_grid.pkl), minus
      the matched normal run.
Then mean over the 10 seeds per step and the peak (lowest for reliability). Also: the peak time, the pooled requests and
charging EVs in the ring at the peak step (mean over seeds), and, as a note only, the same peak with steps of fewer than 10
requests / EVs left out per seed. Output data/v25_final3_ring.csv (refuses to overwrite).
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("<original_home>/EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123/rrB_W20RS")
OUT = ROOT / "tables_v25_outage_options"
sys.path.insert(0, str(ROOT / "scripts/v22_final"))
import outB_data as BD  # noqa: E402  (RING, curves cache; read only)

SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
BE_ON = 62.0 + 10.0 / 60.0
WIN = 31.2 + 48.0
TAG = {"none": "koep_none", "het": "koep_het", "uniform": "koep_uniform", "normal": "normal"}
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]
RING = BD.RING


def clock(t):
    m = int(round((BE_ON + t) * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def ratio(S, N):
    with np.errstate(all="ignore"):
        return np.where(N > 0, S / np.maximum(N, 1e-12), np.nan)


def main():
    f = OUT / "data/v25_final3_ring.csv"
    if f.exists():
        sys.exit("exists; never overwrite")
    OD = pickle.loads((ROOT / "figures_v21_outage_v11/data/od_data_berlin.pkl").read_bytes())
    G = pickle.loads((OUT / "data/berlin_grid.pkl").read_bytes())
    CV = BD.curves()
    ts = OD["steps"]
    gs = lambda t, s, k: sum(OD["data"][f"BE__{TAG[t]}__s{s}"]["res"][a][k] for a in RING)  # noqa: E731
    rows = []
    for r in RESP:
        R, W, NR, NW = [], [], [], []
        for s in SEEDS:
            R.append(ratio(gs(r, s, "rS"), gs(r, s, "rN")) - ratio(gs("normal", s, "rS"), gs("normal", s, "rN")))
            W.append(np.where(gs(r, s, "wN") > 0, gs(r, s, "wS") / np.maximum(gs(r, s, "wN"), 1), 0.0)
                     - np.where(gs("normal", s, "wN") > 0, gs("normal", s, "wS") / np.maximum(gs("normal", s, "wN"), 1), 0.0))
            NR.append(gs(r, s, "rN"))
            NW.append(gs(r, s, "wN"))
        R, W, NR, NW = map(np.array, (R, W, NR, NW))
        tu = np.asarray(CV[r][SEEDS[0]]["ring"]["t_uf"], float)
        U = np.array([CV[r][s]["ring"]["uf_inc"] for s in SEEDS], float)
        gh = G["h"] - BE_ON
        ai = [a - 1 for a in RING]
        with np.errstate(all="ignore"):
            NV = np.nanmean(G["data"][r]["nvd_delta"][:, ai, :], 1) - np.nanmean(G["data"]["normal"]["nvd_delta"][:, ai, :], 1)
            TL = np.nanmean(G["data"][r]["tlr"][:, ai, :], 1) - np.nanmean(G["data"]["normal"]["tlr"][:, ai, :], 1)
        series = {"uf": (tu, U, None, True), "rel": (ts, R, NR, False), "wt": (ts, W, NW, False),
                  "nvd": (gh, NV, None, True), "tlr": (gh, TL, None, True)}
        for k, (t, X, N, al) in series.items():
            w = ((t > -0.5 + 1e-9) if al else (t >= -1e-9)) & (t < WIN - 1e-9)
            with np.errstate(all="ignore"):
                m = np.nanmean(X, 0)
            idx = np.where(w & np.isfinite(m))[0]
            j = idx[np.argmin(m[idx])] if k == "rel" else idx[np.argmax(m[idx])]
            row = dict(resp=r, ind=k, value=float(m[j]), t=float(t[j]), clock=clock(float(t[j])),
                       seed_lo=float(np.nanmin(X[:, j])), seed_hi=float(np.nanmax(X[:, j])))
            if N is not None:
                row["n_mean"] = float(N[:, j].mean())
                row["n_min"] = float(N[:, j].min())
                X10 = np.where(N >= 10, X, np.nan)
                with np.errstate(all="ignore"):
                    m10 = np.nanmean(X10, 0)
                ok = idx[np.isfinite(m10[idx])]
                j10 = ok[np.argmin(m10[ok])] if k == "rel" else ok[np.argmax(m10[ok])]
                row.update(value_min10=float(m10[j10]), clock_min10=clock(float(t[j10])),
                           seeds_at_min10=int(np.isfinite(X10[:, j10]).sum()), n_mean_min10=float(N[:, j10].mean()))
            rows.append(row)
    T = pd.DataFrame(rows)
    T.to_csv(f, index=False)
    pd.set_option("display.width", 220)
    print(T.to_string())


if __name__ == "__main__":
    main()
