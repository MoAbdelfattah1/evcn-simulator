"""v25_final4_grid.py (v25, 29 Oct 2026; read only, no simulation): grid rows of TABLE_OUTAGE_FINAL_v4 with the
maximum-table method of the earlier outage study (the tipping point study).

The tipping point study method (verified in tipping_work_v55/pipeline/source_scripts/build_tables_v9.py, lines 22-24, 42-43, 54-61;
definition 'maximum_table_nvd_tlr' in pipeline/output/canonical_results_metadata.json):
  rows:     aggregated_metrics.csv, day >= 3 (warm-up days 1 and 2 left out), district_id != 1;
  normal:   ONE global median over all rows of the normal run (every district except D1, every step from day 3,
            NVD rows with nvd_delta >= 0.99 left out)  -> 0.0134805 p.u. and 0.474169 in the tipping point study;
  scenario: the outaged district(s) also left out; NVD = max(nvd_delta where < 0.99), TLR = max(tlr), over every
            remaining district and step from day 3 to the end of the run;
  value:    scenario maximum minus the global normal median. Not paired by seed, district or time.
Applied here per run (seed), then the mean over the 10 seeds of the per run value (spread = min and max over seeds).
Windows: (a) the v3 table window, steps starting in [onset, onset + 79 h) (six district: hours 60 to 139; Berlin: the
clock half hour that holds the 14:10 onset to onset + 79.2 h), (b) the whole run after warm-up (day >= 3).
Baselines: (1) own normal: one global median pooled over the 10 own normal runs (the tipping point study rule, all locations except
D1 for six district / all 58 planning areas for Berlin, day >= 3); (2) the tipping point study's fixed 0.0134805 / 0.474169;
(3) a check: per seed matched normal median. Also the same statistic on the normal runs themselves (what the method
reads when there is no outage).
Berlin: ring of 13 planning areas (outB_data.RING) = the locations of the max; dark areas are not in the ring.
Output data/v25_final4_grid_long.csv, v25_final4_grid_perseed.csv (never overwrites).
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path("<original_home>/EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123/rrB_W20RS")
OUT = ROOT / "tables_v25_outage_options/data"
RUNS = Path("<original_home>/EVCN_RUNS/EVCN_RUNPACK_20261003/runs")
BV = ROOT / "data/berlin_partE1_view/runs"
sys.path.insert(0, str(ROOT / "scripts/v22_final"))
import outB_data as BD  # noqa: E402  read only (RING)
SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
P1 = {"nvd": 0.0134805, "tlr": 0.474169}
COLS = ["day", "district_id", "time_bin", "nvd_delta", "tlr", "tlr_incl_transformers", "nvd_valid", "tlr_valid"]
CASES = {"six": dict(path=lambda t, s: RUNS / f"R__{t}__s{s}" / "aggregated_metrics.csv",
                     tag={"none": "d4_none", "het": "d4_het", "uniform": "d4_uniform", "normal": "normal"},
                     base_locs=lambda d: d != 1, max_locs=lambda d: (d != 1) & (d != 4), on=60.0, win=79.0, aligned=False),
         "berlin": dict(path=lambda t, s: BV / f"BE__{t}__s{s}" / "aggregated_metrics.csv.gz",
                        tag={"none": "koep_none", "het": "koep_het", "uniform": "koep_uniform", "normal": "normal"},
                        base_locs=lambda d: d > 0, max_locs=lambda d: d.isin(BD.RING), on=62.0 + 10 / 60, win=31.2 + 48.0,
                        aligned=True)}


def read(case, t, s):
    a = pd.read_csv(CASES[case]["path"](CASES[case]["tag"][t], s), usecols=COLS)
    a = a[a.day >= 3].copy()
    a["h"] = (a.day - 1) * 24 + a.time_bin / 2.0
    a["nv"] = a.nvd_delta.where(a.nvd_delta < 0.99)
    return a


def in_win(c, a):
    t = a.h - c["on"]
    return ((t > -0.5 + 1e-9) if c["aligned"] else (t >= -1e-9)) & (t < c["win"] - 1e-9)


def main():
    f1, f2 = OUT / "v25_final4_grid_long.csv", OUT / "v25_final4_grid_perseed.csv"
    if f1.exists() or f2.exists():
        sys.exit("exists; never overwrite")
    per = []
    for case, c in CASES.items():
        N = {s: read(case, "normal", s) for s in SEEDS}
        pooled = pd.concat([N[s][c["base_locs"](N[s].district_id)] for s in SEEDS])
        own = {"nvd": float(pooled.nv.median()), "tlr": float(pooled.tlr.median()),
               "tlrx": float(pooled.tlr_incl_transformers.median())}
        print(case, "own pooled normal medians", own, flush=True)
        for t in RESP + ["normal"]:
            for s in SEEDS:
                a = N[s] if t == "normal" else read(case, t, s)
                nb = N[s][c["base_locs"](N[s].district_id)]
                seedmed = {"nvd": float(nb.nv.median()), "tlr": float(nb.tlr.median())}
                m = a[c["max_locs"](a.district_id)]
                for wname, sel in (("window", in_win(c, m)), ("whole", pd.Series(True, index=m.index))):
                    x = m[sel]
                    jn, jt = x.nv.idxmax(), x.tlr.idxmax()
                    per.append(dict(case=case, resp=t, seed=s, window=wname,
                                    nvd_max=float(x.nv.max()), tlr_max=float(x.tlr.max()),
                                    tlrx_max=float(x.tlr_incl_transformers.max()),
                                    nvd_own=float(x.nv.max()) - own["nvd"], tlr_own=float(x.tlr.max()) - own["tlr"],
                                    nvd_p1=float(x.nv.max()) - P1["nvd"], tlr_p1=float(x.tlr.max()) - P1["tlr"],
                                    nvd_seedmed=float(x.nv.max()) - seedmed["nvd"], tlr_seedmed=float(x.tlr.max()) - seedmed["tlr"],
                                    own_nvd_med=own["nvd"], own_tlr_med=own["tlr"],
                                    nvd_at_h=float(x.h[jn]), nvd_at_loc=int(x.district_id[jn]),
                                    tlr_at_h=float(x.h[jt]), tlr_at_loc=int(x.district_id[jt]),
                                    n_nvd_invalid_flag=int((~x.nvd_valid.astype(bool)).sum()),
                                    n_nvd_ge099=int((x.nvd_delta >= 0.99).sum()),
                                    n_tlr_invalid_flag=int((~x.tlr_valid.astype(bool)).sum())))
            print(case, t, "done", flush=True)
    P = pd.DataFrame(per)
    P.to_csv(f2, index=False)
    vals = ["nvd_own", "tlr_own", "nvd_p1", "tlr_p1", "nvd_seedmed", "tlr_seedmed", "nvd_max", "tlr_max", "tlrx_max"]
    L = P.groupby(["case", "window", "resp"])[vals].agg(["mean", "min", "max"])
    L.columns = [f"{a}_{b}" for a, b in L.columns]
    L = L.reset_index()
    L.to_csv(f1, index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
    print(L[["case", "window", "resp"] + [f"{v}_{s}" for v in ("nvd_own", "tlr_own", "nvd_p1", "tlr_p1") for s in ("mean", "min", "max")]].round(4).to_string())


if __name__ == "__main__":
    main()
