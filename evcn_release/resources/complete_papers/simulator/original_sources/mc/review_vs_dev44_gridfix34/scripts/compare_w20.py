#!/usr/bin/env python3
"""W20 normal Monte Carlo against the dev44 and gridfix34 normal Monte Carlos (300 replications each, same seeds,
same order, 21-day runs, 7 warm-up days; weekly values of days 8 to 14). Same metrics, same formulas as the dev44
review (VARIATION_DEV44_VS_GRIDFIX34.md, scripts variation_compare.py / analyze_dev44.py):
- W20 per-run metrics: host_b_lane/analysis/per_run/s{seed}.json, written by the same mc_metrics.py module as
  dev44 (station_queue_history optional; W20 writes no station queue file, so the per-station UF spread is not
  computed for W20).
- dev44: SIMULATOR_NORMAL_MC_DEV44_20261113/analysis/{replication_metrics_all,daily_all}.csv
- gridfix34: SIMULATOR_NORMAL_OPERATION_MC_EXT_20261106_v1/analysis/{replication_metrics_all.csv,daily_21days/daily_all.csv}
Reports levels (means, 95 % CI, paired same-seed differences) and variation (CV, CI half widths, central 95 %, week 3
against week 2, runs for ±1 %, pooling check, Brown-Forsythe test). Descriptive only: no choice between engines.
Usage: compare_w20.py   (uses every W20 run present, in manifest order; reports the contiguous prefix N)
"""
import csv, json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parents[1]
LANE = HERE.parent / "host_b_lane"
DEV = Path("<original_home>/EVCN_RUNS/SIMULATOR_NORMAL_MC_DEV44_20261113/analysis")
EXT = Path("<original_home>/EVCN_RUNS/SIMULATOR_NORMAL_OPERATION_MC_EXT_20261106_v1/analysis")
OUT = HERE / "analysis"
M = [("energy_per_ev_kwh_day", "energy_per_ev_kwh", "Energy per EV and day (kWh)"),
     ("peak_ev_load_mw", "peak_ev_load_mw", "Weekly peak EV load (MW)"),
     ("peak_total_load_mw", None, "Weekly peak total load (MW)"),
     ("mean_public_uf", "mean_public_uf", "Mean public UF"),
     ("peak_network_uf", "peak_network_uf", "Peak network UF"),
     ("served_share", None, "Charging attempts served (share)"),
     ("stranded", "stranded", "Stranded EVs per replication and week"),
     ("mean_wait_min", "queue_min", "Queueing time (min)")]
AGG = {"energy_per_ev_kwh": "mean", "peak_ev_load_mw": "max", "mean_public_uf": "mean", "peak_network_uf": "max",
       "queue_min": "mean", "stranded": "sum"}
ENG = ("W20", "dev44", "gridfix34")

# ---- W20 per-run metrics in manifest order (contiguous prefix only) ----
order = list(csv.DictReader((LANE / "manifests" / "campaign_w20_mc.csv").open()))
rows, daily, missing_first = [], [], None
for r in order:
    p = LANE / "analysis" / "per_run" / f"s{r['seed']}.json"
    if not p.is_file():
        missing_first = missing_first or r["seed"]; continue
    j = json.loads(p.read_text())
    assert j["from_archive_equals_raw"] is True, p
    w2 = {k: v for k, v in j["w2"].items() if not k.startswith("_")}
    rows.append({"order": int(r["order"]), "seed": int(r["seed"]), **w2})
    for day, v in j["daily"].items():
        daily.append({"seed": int(r["seed"]), "day": int(day), **v, "week": (int(day) - 1) // 7 + 1})
w20 = pd.DataFrame(rows)
contig = 0
for i, r in enumerate(order):
    if i < len(rows) and rows[i]["seed"] == int(r["seed"]):
        contig += 1
    else:
        break
w20_all_n = len(w20)
w20 = w20.iloc[:contig]
N = len(w20)
dw = pd.DataFrame(daily); dw = dw[dw.seed.isin(w20.seed)]
dev = pd.read_csv(DEV / "replication_metrics_all.csv").iloc[:N]
gf = pd.read_csv(EXT / "replication_metrics_all.csv").iloc[:N]
assert w20.seed.tolist() == dev.seed.tolist() == gf.seed.tolist(), "seed order differs"
ddev = pd.read_csv(DEV / "daily_all.csv"); ddev = ddev[ddev.seed.isin(w20.seed)]
dgf = pd.read_csv(EXT / "daily_21days" / "daily_all.csv"); dgf = dgf[dgf.seed.isin(w20.seed)]
w20.to_csv(OUT / "replication_metrics_w20.csv", index=False)
dw.to_csv(OUT / "daily_w20.csv", index=False)
DF = {"W20": (w20, dw), "dev44": (dev, ddev), "gridfix34": (gf, dgf)}


def weeks(daily, m, monsat):
    d = daily[~daily.day.isin([14, 21])] if monsat else daily
    w = d[d.week.isin([2, 3])].groupby(["seed", "week"])[m].agg(AGG[m]).unstack("week")
    return w[2], w[3]


tq = stats.t.ppf(0.975, N - 1)
lev, var = [], []
for col, dcol, label in M:
    rec = {"metric": col, "output": label}
    for name in ENG:
        df, dd = DF[name]
        v = df[col].to_numpy(float); m, sd = v.mean(), v.std(ddof=1)
        rec[f"{name}_mean"] = m; rec[f"{name}_sd"] = sd
        rec[f"{name}_ci95_half"] = tq * sd / np.sqrt(N)
        rec[f"{name}_cv_pct"] = 100 * sd / m if m else np.nan
        rec[f"{name}_ci95_rel_half_pct"] = 100 * tq * sd / np.sqrt(N) / m if m else np.nan
        rec[f"{name}_ci95_rel_half_pct_n10"] = 100 * stats.t.ppf(0.975, 9) * sd / np.sqrt(10) / m if m else np.nan
        rec[f"{name}_p2_5_rel_pct"] = 100 * (np.percentile(v, 2.5) / m - 1) if m else np.nan
        rec[f"{name}_p97_5_rel_pct"] = 100 * (np.percentile(v, 97.5) / m - 1) if m else np.nan
        rec[f"{name}_runs_for_1pct"] = int(np.ceil((1.96 * rec[f"{name}_cv_pct"]) ** 2)) if m else None
        k = min(30, N // 2)
        first, rest = df.iloc[:k][col], df.iloc[k:][col]
        rec[f"{name}_pool_welch_p"] = float(stats.ttest_ind(first, rest, equal_var=False).pvalue) \
            if (first.std() > 0 or rest.std() > 0) and len(rest) > 1 else np.nan
        if dcol:
            for tag, ms in (("full", False), ("monsat", True)):
                a, b = weeks(dd, dcol, ms)
                rec[f"{name}_w3_vs_w2_{tag}_pct"] = 100 * (b.mean() / a.mean() - 1) if a.mean() else np.nan
    if col == "stranded":
        for name in ENG:
            tot = int(DF[name][0][col].sum())
            rec[f"{name}_rate_lo"] = (stats.chi2.ppf(0.025, 2 * tot) / 2 if tot else 0.0) / N
            rec[f"{name}_rate_hi"] = stats.chi2.ppf(0.975, 2 * tot + 2) / 2 / N
    for other in ("dev44", "gridfix34"):
        a, b = w20[col].to_numpy(float), DF[other][0][col].to_numpy(float)
        d = a - b
        rec[f"W20_minus_{other}"] = d.mean()
        rec[f"W20_minus_{other}_ci95_half"] = tq * d.std(ddof=1) / np.sqrt(N) if d.std() > 0 else 0.0
        rec[f"W20_vs_{other}_rel_pct"] = 100 * (a.mean() / b.mean() - 1) if abs(b.mean()) > 1e-3 else np.nan
        rec[f"W20_vs_{other}_paired_p"] = float(stats.ttest_rel(a, b).pvalue) if d.std() > 0 else np.nan
        ra, rb = a / a.mean() if a.mean() else a, b / b.mean() if b.mean() else b
        rec[f"cv_ratio_W20_over_{other}"] = rec["W20_cv_pct"] / rec[f"{other}_cv_pct"] if rec[f"{other}_cv_pct"] else np.nan
        rec[f"equal_rel_spread_p_W20_vs_{other}"] = float(stats.levene(ra, rb, center="median").pvalue) \
            if a.mean() and b.mean() and ra.std() > 0 else np.nan
    var.append(rec)
res = pd.DataFrame(var)
res.to_csv(OUT / "w20_vs_dev44_vs_gridfix34.csv", index=False)
# last-day truncation check (day 21 vs day 14, both Sundays)
last = {}
for name in ENG:
    p_ = DF[name][1].pivot(index="seed", columns="day")
    last[name] = {m: float(100 * (p_[(m, 21)].mean() / p_[(m, 14)].mean() - 1)) for m in AGG if p_[(m, 14)].mean()}


def f(x, d=2):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{d}f}"


r = res.set_index("metric")
def tri(x, k, d=2):
    return " \\| ".join(f(x[f"{e}_{k}"], d) for e in ENG)
dig = {"energy_per_ev_kwh_day": 3, "peak_ev_load_mw": 2, "peak_total_load_mw": 2, "mean_public_uf": 4,
       "peak_network_uf": 4, "served_share": 5, "stranded": 2, "mean_wait_min": 3}
L = ["# W20 normal Monte Carlo against dev44 and gridfix34", "",
     f"{N} replications per engine{' (W20 complete)' if N == 300 else f' (W20 contiguous prefix; {w20_all_n} W20 runs present)'}, "
     "the same seeds in the same order, 21-day runs, 7 warm-up days, weekly values of days 8 to 14. "
     "W20 = engine 1.1.0.dev44+gridfix34variants1 (W20 proposal; not a decision). Same metric module and the same "
     "formulas as the dev44 review (`VARIATION_DEV44_VS_GRIDFIX34.md`). Source: `analysis/w20_vs_dev44_vs_gridfix34.csv` "
     "(script `scripts/compare_w20.py`). Descriptive only.", "",
     "## 1. Levels (mean over replications, ± 95 % CI half width)", "",
     "| Output | W20 | dev44 | gridfix34 | W20 − dev44 (%) | p (paired) | W20 − gridfix34 (%) | p (paired) |",
     "|---|---|---|---|---|---|---|---|"]
for col, dcol, label in M:
    x = r.loc[col]; d = dig[col]
    L.append(f"| {label} | " + " | ".join(f"{f(x[f'{e}_mean'], d)} ± {f(x[f'{e}_ci95_half'], d)}" for e in ENG)
             + f" | {f(x['W20_vs_dev44_rel_pct'])} | {f(x['W20_vs_dev44_paired_p'], 3)} | {f(x['W20_vs_gridfix34_rel_pct'])} | {f(x['W20_vs_gridfix34_paired_p'], 3)} |")
x = r.loc["stranded"]
L += ["", "Stranded EVs, Poisson 95 % interval of the rate per replication and week: " +
      "; ".join(f"{e} {f(x[f'{e}_mean'])} ({f(x[f'{e}_rate_lo'])} to {f(x[f'{e}_rate_hi'])})" for e in ENG) + ".",
      "Queueing time: W20 and dev44 use the same observed-wait definition (same metric module); the gridfix34 value is "
      "the Erlang C expected queueing time, so W20 against gridfix34 is not like for like for this row.", "",
      "## 2. Variation (relative to each engine's own mean)", "",
      f"| Output | CV across runs (%) | 95 % CI half width, n = {N} (%) | 95 % CI half width, n = 10 (%) | Central 95 % of runs (% of mean) | Week 3 − week 2, Mon–Sat (%) | Week 3 − week 2, full week (%) | Runs for ±1 % | Pooling p (first 30 vs rest) |",
      "|---|---|---|---|---|---|---|---|---|"]
for col, dcol, label in M:
    if col == "mean_wait_min":
        continue
    x = r.loc[col]
    cen = " \\| ".join(f"{f(x[f'{e}_p2_5_rel_pct'],1)} to {f(x[f'{e}_p97_5_rel_pct'],1)}" for e in ENG)
    wk = (tri(x, "w3_vs_w2_monsat_pct"), tri(x, "w3_vs_w2_full_pct")) if dcol else ("–", "–")
    L.append(f"| {label} | {tri(x,'cv_pct')} | {tri(x,'ci95_rel_half_pct',3)} | {tri(x,'ci95_rel_half_pct_n10')} | {cen} | {wk[0]} | {wk[1]} | "
             + " \\| ".join(str(int(x[f'{e}_runs_for_1pct'])) for e in ENG) + f" | {tri(x,'pool_welch_p')} |")
L += ["", "Each cell: W20 | dev44 | gridfix34. Definitions as in the dev44 review. Day 21 against day 14 (energy per EV): "
      + "; ".join(f"{e} {f(last[e].get('energy_per_ev_kwh'),1)} %" for e in ENG) + ".", "",
      "Brown-Forsythe test of equal relative spread, W20 against dev44: "
      + "; ".join(f"{lab.split(' (')[0]} CV ratio {f(r.loc[c,'cv_ratio_W20_over_dev44'])}, p = {f(r.loc[c,'equal_rel_spread_p_W20_vs_dev44'],3)}" for c, _, lab in M if c != "mean_wait_min") + ".",
      "", "W20 against gridfix34: "
      + "; ".join(f"{lab.split(' (')[0]} CV ratio {f(r.loc[c,'cv_ratio_W20_over_gridfix34'])}, p = {f(r.loc[c,'equal_rel_spread_p_W20_vs_gridfix34'],3)}" for c, _, lab in M if c != "mean_wait_min") + "."]
(HERE / "W20_VS_DEV44_GRIDFIX34.md").write_text("\n".join(L) + "\n")
json.dump({"N": N, "w20_runs_present": w20_all_n, "first_missing_seed": missing_first, "day21_vs_day14_pct": last},
          open(OUT / "result.json", "w"), indent=1)
print("\n".join(L))
