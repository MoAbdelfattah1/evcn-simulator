"""P1 indicators (12 Nov 2026): Table 3 rule and the tipping point study rule on the replayed district steps, both engine versions,
three responses, AC-only and with non-AC (DC fallback) steps included; non-AC counts with time stamps; gates on the
stored dev44 values. Reads only tipping_replay/outputs and the stored dev44 run files; writes tipping_replay/results/.

Table 3 rule (RESULTS_REPRESENTATION_20261005/scripts/v25_outage_table_options/v25_data.py six_series + stats, and
scripts/v24_grid_preview/grid_data.py): per seed, district (D1, D2, D3, D5, D6) and 30 min step, outage run minus the
matched normal run (same seed); per seed and step the worst (highest) district; mean over the 10 seeds per step (nanmean);
peak over steps that start in [0, 79) h after the onset (hour 60). Rows with nvd_valid / tlr_valid False are NaN.
The tipping point study rule (tipping SCR/build_tables_v9.py L22-24, L42-43, L54-55, L61; as v25_final4_grid.py 'whole'): per seed the
maximum over the districts other than D1 and the dark D4 and over every step from day 3 to the end of the run, NVD only
over nvd_delta < 0.99, TLR over every value; minus one median pooled over the 10 normal runs, districts 2 to 6, every step
from day 3; then mean (min, max) over the seeds.
Step sets:
  ac_only : a step counts only when the scenario solve and the no-EV baseline solve are both AC
            (power_flow_mode == base_power_flow_mode == 'ac'); other steps are NaN.
  all     : every step; a non-AC step keeps the engine's own numbers: TLR = the DC fallback line loading, NVD = the
            engine's nvd_delta (0 p.u. written for the voltage, so nvd_delta = 1.0 = the tipping point study's practice); validity flags
            are ignored for the outage-run districts that keep power.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

P1 = Path.home() / "EVCN_RUNS/SIMULATOR_PAPER_EXTREME_GRID_20261112/tipping_replay"
OUTP = P1 / "outputs"
RES = P1 / "results"
RES.mkdir(exist_ok=True)
DEV44_RUNS = Path.home() / "EVCN_RUNS/EVCN_RUNPACK_20261003/runs"
V25 = Path.home() / "EVCN_RUNS/RESULTS_REPRESENTATION_20261005/tables_v25_outage_options/data"
SEEDS = [42 + 100_000 * k for k in range(10)]
RESP = ["none", "het", "uniform"]
RN = {"none": "routine", "het": "mixed", "uniform": "precautionary"}
FAM = {"none": "d4_none", "het": "d4_het", "uniform": "d4_uniform", "normal": "normal"}
ON, WIN = 60.0, 79.0
UNITS = [1, 2, 3, 5, 6]
DAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]


def clock(h):
    m = int(round(h * 60))
    return f"{DAYS[(m // 1440) % 7]} {(m % 1440) // 60:02d}:{m % 60:02d}"


def load(version, mode, fam, seed):
    return pd.read_csv(OUTP / version / mode / f"R__{fam}__s{seed}" / "district_steps.csv.gz")


def stored_dev44(fam, seed):
    cols = ["day", "district_id", "time_bin", "nvd_delta", "tlr", "nvd_valid", "tlr_valid", "power_flow_mode",
            "base_power_flow_mode"]
    return pd.read_csv(DEV44_RUNS / f"R__{fam}__s{seed}" / "aggregated_metrics.csv", usecols=cols)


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


def tipping(get, steps):
    def prep(d, fam):
        d = d[d.day >= 3].copy()
        d = d[d.district_id != 1]
        if steps == "ac_only":
            ac = (d.power_flow_mode == "ac") & (d.base_power_flow_mode == "ac")
            d = d[ac]
        d["nv"] = d.nvd_delta.where(d.nvd_delta < 0.99)
        d["h"] = (d.day - 1) * 24 + d.time_bin / 2.0
        return d
    pooled = pd.concat([prep(get("normal", s), "normal") for s in SEEDS])
    med = {"nvd": float(pooled.nv.median()), "tlr": float(pooled.tlr.median())}
    out = {"normal_median": med}
    for r in RESP + ["normal"]:
        per = []
        for s in SEEDS:
            d = prep(get(FAM[r], s), FAM[r])
            x = d[d.district_id != 4]
            jn, jt = x.nv.idxmax(), x.tlr.idxmax()
            per.append(dict(seed=s, nvd=float(x.nv.max()) - med["nvd"], tlr=float(x.tlr.max()) - med["tlr"],
                            nvd_raw=float(x.nv.max()), tlr_raw=float(x.tlr.max()),
                            nvd_at=f"D{int(x.district_id[jn])} {clock(float(x.h[jn]))} (h {float(x.h[jn]):.1f})",
                            tlr_at=f"D{int(x.district_id[jt])} {clock(float(x.h[jt]))} (h {float(x.h[jt]):.1f})",
                            tlr_at_mode=str(x.power_flow_mode[jt])))
        P = pd.DataFrame(per)
        out[r] = dict(nvd=float(P.nvd.mean()), nvd_min=float(P.nvd.min()), nvd_max=float(P.nvd.max()),
                      tlr=float(P.tlr.mean()), tlr_min=float(P.tlr.min()), tlr_max=float(P.tlr.max()), perseed=per)
    return out


def nonac(version, mode):
    rows = []
    for r in RESP + ["normal"]:
        for s in SEEDS:
            I = pd.read_csv(OUTP / version / mode / f"R__{FAM[r]}__s{s}" / "intervals.csv.gz",
                            usecols=["start_h", "end_h", "solver", "base_solver", "blocked"])
            bad = I[(I.solver != "ac") | (I.base_solver != "ac")]
            outage = (I.start_h >= ON - 1e-9) & (I.start_h < ON + 31 - 1e-9)
            rows.append(dict(version=version, mode=mode, resp=r, seed=s, n_intervals=len(I),
                             n_nonac=int((I.solver != "ac").sum()), n_base_nonac=int((I.base_solver != "ac").sum()),
                             n_nonac_in_outage=int(((I.solver != "ac") & outage).sum()),
                             n_nonac_in_table3_window=int(((I.solver != "ac") & (I.start_h >= ON - 1e-9) & (I.start_h < ON + WIN - 1e-9)).sum()),
                             times=";".join(f"{clock(h)}(h{h:g},{m}/{b})" for h, m, b in zip(bad.start_h, bad.solver, bad.base_solver))))
    return pd.DataFrame(rows)


def main():
    rep = {}
    # ---------------- gate 5a: Table 3 rule on the stored dev44 aggregated_metrics.csv, and on the orig replay
    H10 = np.arange(0.0, 240.0, 0.5)
    ref = pd.read_csv(V25 / "v25_long.csv")
    ref = ref[(ref.case == "six") & (ref.row == "six_all")].set_index(["ind", "resp"])["v_peakmean"]
    g_st = table3(lambda f, s: stored_dev44(f, s), "valid", H10)
    g_rp = table3(lambda f, s: load("dev44", "orig", f, s), "valid", H10)
    gate = []
    for ind in ("nvd", "tlr"):
        for r in RESP:
            gate.append(dict(ind=ind, resp=r, v25_long=float(ref[(ind, r)]), stored_csv=g_st[ind][r]["value"],
                             replay_orig=g_rp[ind][r]["value"],
                             diff_stored=abs(g_st[ind][r]["value"] - float(ref[(ind, r)])),
                             diff_replay=abs(g_rp[ind][r]["value"] - float(ref[(ind, r)]))))
    G = pd.DataFrame(gate)
    G.to_csv(RES / "gate_table3_rule_dev44.csv", index=False)
    rep["gate_table3"] = gate
    print(G.to_string())
    # gate for the tipping point study rule code: v25_final4_grid 'whole' own-median values from the stored dev44 runs
    f4 = pd.read_csv(V25 / "v25_final4_grid_long.csv")
    f4 = f4[(f4.case == "six") & (f4.window == "whole")].set_index("resp")
    p_st = tipping(lambda f, s: stored_dev44(f, s), "all")
    p_rp = tipping(lambda f, s: load("dev44", "orig", f, s), "all")
    gp = []
    for r in RESP + ["normal"]:
        for ind in ("nvd", "tlr"):
            gp.append(dict(ind=ind, resp=r, v25_final4_whole=float(f4.loc[r, f"{ind}_own_mean"]), stored_csv=p_st[r][ind],
                           replay_orig=p_rp[r][ind]))
    GP = pd.DataFrame(gp)
    GP.to_csv(RES / "gate_tipping_rule_dev44.csv", index=False)
    print(GP.to_string())
    rep["gate_tipping"] = gp
    # ---------------- indicators
    rows, p1rows = [], []
    for version, ndays in (("dev44", 10), ("gf34", 14)):
        H = np.arange(0.0, ndays * 24.0, 0.5)
        for mode in ("orig", "p1"):
            for steps in ("ac_only", "all"):
                get = lambda f, s, v=version, m=mode: load(v, m, f, s)  # noqa: E731
                T3 = table3(get, steps, H)
                P = tipping(get, steps)
                for ind in ("nvd", "tlr"):
                    for r in RESP:
                        rows.append(dict(version=version, mode=mode, rule="table3", steps=steps, ind=ind, resp=r,
                                         **T3[ind][r]))
                        rows.append(dict(version=version, mode=mode, rule="tipping", steps=steps, ind=ind, resp=r,
                                         value=P[r][ind], seed_lo=P[r][f"{ind}_min"], seed_hi=P[r][f"{ind}_max"],
                                         normal_median=P["normal_median"][ind], normal_run_score=P["normal"][ind]))
                    for r in RESP + ["normal"]:
                        for p in P[r]["perseed"]:
                            p1rows.append(dict(version=version, mode=mode, steps=steps, resp=r, **p))
                print(version, mode, steps, "done", flush=True)
    R = pd.DataFrame(rows)
    R.to_csv(RES / "indicators_long.csv", index=False)
    pd.DataFrame(p1rows).drop_duplicates().to_csv(RES / "tipping_rule_perseed.csv", index=False)
    NA = pd.concat([nonac(v, m) for v in ("dev44", "gf34") for m in ("orig", "p1")], ignore_index=True)
    NA.to_csv(RES / "nonac_counts.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
    print(R[R["mode"] == "p1"].to_string())
    print(NA.groupby(["version", "mode", "resp"])[["n_nonac", "n_base_nonac", "n_nonac_in_outage"]].agg(["sum", "min", "max"]))
    (RES / "gates_indicators.json").write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
