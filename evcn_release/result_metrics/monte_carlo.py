"""Monte Carlo statistics of the simulator paper from saved per run results.

This module calculates, without running a simulation:

* the six district outage comparison over any number of matched sets (a normal 14 day run and the routine,
  mixed and precautionary outage runs with the same seed): the means of Table 3 with their 95% intervals,
  the uncertainty by number of runs and the band values of the outage figure;
* the six district normal operation over the runs of 21 days: the uncertainty of the busiest district, the
  band values of the normal operation figure and the whole network at its busiest half hour;
* the Berlin normal operation over its ten runs per fleet: the whole city at its busiest half hour.

The arithmetic follows the original analysis scripts of the Monte Carlo assessment line by line; each function
names its source. Statistics:

* value: extreme of the mean over runs (or matched sets) of the per run worst powered district, lowest for
  connection reliability, highest otherwise;
* 95% interval: percentile bootstrap over whole runs (or whole matched sets), B = 2000 resamples, a fresh
  numpy generator seeded 20261130 for each number of runs, idx = rng.integers(0, n, n) drawn B times in sequence,
  the same indices for every quantity, the worst district and the time of the extreme chosen again in every
  resample, numpy linear quantiles 0.025 and 0.975;
* uncertainty: the longer side of the interval, max(value - lower end, upper end - value), in percent of |value|.
"""
from __future__ import annotations

import io
import math
import tempfile
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from . import simulator_grid_mean_core as G
from . import simulator_mean_core as T
from .recorded_measurement_stage import _load_service, _six_aggregate, _six_uf

# Time steps without a value (for example the districts without power) give all-NaN slices; numpy warns about them,
# and the original scripts ignored these warnings in the same way.
warnings.filterwarnings("ignore", message="All-NaN slice encountered", category=RuntimeWarning)
warnings.filterwarnings("ignore", message="Mean of empty slice", category=RuntimeWarning)

B, GENERATOR_SEED = 2000, 20261130
CHECKPOINTS = (10, 25, 50, 100, 150, 200, 250, 300)
RESPONSES = {"none": "routine", "het": "mixed", "uniform": "precautionary"}
FAMILY_CODE = {"normal": "normal", "routine": "d4_none", "mixed": "d4_het", "precautionary": "d4_uniform"}
INDICATORS = ("uf", "rel", "wt", "nvd", "tlr")
PERIODS = {"main": (0.0, 79.0), "during": (0.0, 31.0), "after": (31.0, 48.0)}

# six district outage clock (six_measures.py)
STEPS = np.arange(-12.0, 96.0, 0.5)
HOURS = np.arange(0.0, 336.0, 0.5)
UNITS = [0, 1, 2, 4, 5]                      # D1, D2, D3, D5, D6: the districts that keep power
CLOCK_NORMAL = {"simulation": {"num_days": 14, "warmup_days": 2, "time_step_minutes": 30},
                "outage": {"enabled": False, "injection_day": 3, "outage_start_hour": 0.0, "outage_duration_h": 0.0,
                           "outage_districts": []}}
CLOCK_OUTAGE = {"simulation": {"num_days": 14, "warmup_days": 2, "time_step_minutes": 30},
                "outage": {"enabled": True, "injection_day": 3, "outage_start_hour": 12.0, "outage_duration_h": 31.0,
                           "outage_districts": [4]}}
MEASUREMENT_FILES = ("service_sums.npz", "aggregated_metrics.csv.gz", "district_steps.csv.gz")

# six district normal operation, 21 days (extract_mc21.py, s2_normal_six.py)
NORMAL_H = np.arange(0.0, 504.0, 0.5)
NORMAL_EDGES = np.arange(0.0, 504.0 + 0.5, 0.5)
NORMAL_DAYS = list(range(8, 15))
NORMAL_WEEK = (168.0, 336.0)                 # days 8 to 14
NORMAL_WINDOW_START, NORMAL_WINDOW_H = 180.0, 79.0   # Monday 12:00 of day 8, the clock hours of the outage window
NEV_SIX = 35000
DAYNAME = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SERVICE_KEYS = ("wS", "wN", "rN", "rS", "tow_n")


# ---------------------------------------------------------------------------------------------- shared statistics
def window(t, win):
    t = np.asarray(t, float)
    return (t >= -1e-9) & (t < win - 1e-9)


def bootstrap_trace(Q: dict, checkpoints) -> pd.DataFrame:
    """c1_trace45.trace (= v7 s1_outage_convergence, v10/v17b/v18 s1_precision_trace, v7 s2_normal_six.run).

    Q: name -> (runs x window steps array in run order, lowest_is_worst). Returns one row per name and checkpoint."""
    rows = []
    for n in checkpoints:
        rng = np.random.default_rng(GENERATOR_SEED)
        idx = np.array([rng.integers(0, n, n) for _ in range(B)])
        cnt = np.zeros((B, n))
        for b in range(B):
            cnt[b] = np.bincount(idx[b], minlength=n)
        for name, (X, low) in Q.items():
            Xn = X[:n]
            fin = np.isfinite(Xn)
            with np.errstate(all="ignore"):
                m = np.nanmean(Xn, 0)
                j = int(np.nanargmin(m) if low else np.nanargmax(m))
                p = float(m[j])
                bm = (cnt @ np.where(fin, Xn, 0.0)) / (cnt @ fin.astype(float))
                bs = np.nanmin(bm, 1) if low else np.nanmax(bm, 1)
            lo, hi = np.quantile(bs, [0.025, 0.975])
            rows.append(dict(quantity=name, n=n, B=B, point=p, index_of_point=j, ci_lo=float(lo), ci_hi=float(hi)))
    D = pd.DataFrame(rows)
    D["longer_side"] = np.maximum(D.point - D.ci_lo, D.ci_hi - D.point)
    D["uncertainty_pct"] = 100 * D.longer_side / D.point.abs()
    return D


def law_quantile(x, q):
    """Order statistic X(floor(n q) + 1) of the finite values (v19 q_law; Law 2023)."""
    x = np.sort(np.asarray(x, float)[np.isfinite(np.asarray(x, float))])
    n = len(x)
    if n == 0:
        return float("nan")
    return float(x[min(int(math.floor(n * q)), n - 1)])


def run_summary(x):
    """v19 summ: mean over runs, 5th and 95th percentile (order statistics), lowest and highest run."""
    x = np.asarray(x, float)
    f = x[np.isfinite(x)]
    return dict(mean=float(f.mean()) if len(f) else float("nan"), p05=law_quantile(f, 0.05), p95=law_quantile(f, 0.95),
                min=float(f.min()) if len(f) else float("nan"), max=float(f.max()) if len(f) else float("nan"),
                sd=float(f.std(ddof=1)) if len(f) > 1 else float("nan"), n=int(len(f)), n_all=int(len(x)))


# ---------------------------------------------------------------------------------------------- six district outage
def find_measurement(roots, family: str, seed: int, name: str) -> Path:
    """Layouts of the saved measurements: runs/<family>-<seed>/ or measures/W20__<code>__s<seed>/ (six_measures.load)."""
    for root in roots:
        root = Path(root)
        for p in (root / "runs" / f"{family}-{seed}" / name, root / "measures" / f"W20__{FAMILY_CODE[family]}__s{seed}" / name):
            if p.is_file():
                return p
    raise FileNotFoundError(f"No saved measurement {name} for {family} run with seed {seed}")


def outage_set_envelopes(roots, seed: int) -> dict:
    """One matched set: the per time step worst powered district of the change from the matched normal run.

    six_measures.load (release functions, original order) followed by the envelopes of prep_data.py."""
    od, agg, gr = {}, {}, {}
    for family, code in (("normal", "normal"), ("routine", "none"), ("mixed", "het"), ("precautionary", "uniform")):
        od[code] = _load_service(find_measurement(roots, family, seed, "service_sums.npz"), "D", 6, STEPS)
        frame = pd.read_csv(find_measurement(roots, family, seed, "aggregated_metrics.csv.gz"), low_memory=False)
        agg[code] = _six_aggregate(frame, CLOCK_NORMAL if family == "normal" else CLOCK_OUTAGE)
        gr[code] = G.arr(pd.read_csv(find_measurement(roots, family, seed, "district_steps.csv.gz"), low_memory=False),
                         "ac_only", HOURS)
    out = {}
    n = od["normal"]
    for code in ("none", "het", "uniform"):
        curve = _six_uf(agg[code], agg["normal"])
        tu = curve[1]["t_uf"].astype(float) - 12.0
        if "tu" in out and not np.array_equal(out["tu"], tu):
            raise ValueError(f"Utilisation time grid differs between responses of seed {seed}")
        out["tu"] = tu
        uf = np.array([curve[d]["uf_inc"] for d in range(1, 7)], float)
        o = od[code]
        rel = np.array([T.ratio(o[d]["rS"], o[d]["rN"]) - T.ratio(n[d]["rS"], n[d]["rN"]) for d in range(1, 7)])
        wt = np.array([T.wf(o[d]["wS"], o[d]["wN"]) - T.wf(n[d]["wS"], n[d]["wN"]) for d in range(1, 7)])
        wt_level = np.array([T.wf(o[d]["wS"], o[d]["wN"]) for d in range(1, 7)])
        nvd = gr[code]["nvd_delta"] - gr["normal"]["nvd_delta"]
        tlr = gr[code]["tlr"] - gr["normal"]["tlr"]
        with np.errstate(all="ignore"):
            out[f"{code}_uf_env"] = np.nanmax(uf[UNITS, :], 0)
            out[f"{code}_rel_env"] = np.nanmin(rel[UNITS, :], 0)
            out[f"{code}_wt_env"] = np.nanmax(wt[UNITS, :], 0)
            out[f"{code}_wtlevel_env"] = np.nanmax(wt_level[UNITS, :], 0)
            out[f"{code}_nvd_env"] = np.nanmax(nvd[UNITS, :], 0)
            out[f"{code}_tlr_env"] = np.nanmax(tlr[UNITS, :], 0)
    normal_wait = np.array([T.wf(n[d]["wS"], n[d]["wN"]) for d in range(1, 7)])
    with np.errstate(all="ignore"):
        out["normal_wtlevel_env"] = np.nanmax(normal_wait[UNITS, :], 0)
    return out


def stack_envelopes(per_set: list, seeds) -> dict:
    """curves.npz layout of prep_data.py: seeds, tu, steps, hours and runs x time arrays."""
    tu = per_set[0]["tu"]
    for s, e in zip(seeds, per_set):
        if not np.array_equal(e["tu"], tu):
            raise ValueError(f"Utilisation time grid differs for seed {s}")
    C = {"seeds": np.array(list(seeds)), "tu": tu, "steps": STEPS, "hours": HOURS}
    for key in per_set[0]:
        if key != "tu":
            C[key] = np.array([e[key] for e in per_set])
    return C


def outage_quantities(C: dict) -> dict:
    """The 45 quantities {routine, mixed, precautionary} x five indicators x {main, during, after} (c1_trace45)."""
    axis = {"uf": ("uf_env", C["tu"]), "rel": ("rel_env", C["steps"]), "wt": ("wt_env", C["steps"]),
            "nvd": ("nvd_env", C["hours"] - 60.0), "tlr": ("tlr_env", C["hours"] - 60.0)}
    Q = {}
    for code, name in RESPONSES.items():
        for ind in INDICATORS:
            key, t = axis[ind]
            for period, (shift, length) in PERIODS.items():
                label = f"{name}.{ind}" if period == "main" else f"{name}.{ind}.{period}"
                Q[label] = (C[f"{code}_{key}"][:, window(t - shift, length)], ind == "rel")
    return Q


def outage_figure_bands(C: dict, n: int) -> pd.DataFrame:
    """Band values of the outage figure (fig9_options.py, variant p90): mean and 5th to 95th percentile of the first
    n matched sets at each time step, for the utilisation factor increase, the connection reliability change and the
    waiting time of each response, and the mean waiting time of the matched normal runs."""
    rows = []
    normal_wait = np.nanmean(C["normal_wtlevel_env"][:n], 0)
    for code, name in RESPONSES.items():
        for panel, (t, key) in {"utilisation_factor_increase_pct": (C["tu"], "uf_env"),
                                "connection_reliability_change": (C["steps"] + 0.5, "rel_env"),
                                "waiting_time_min": (C["steps"] + 0.5, "wtlevel_env")}.items():
            X = C[f"{code}_{key}"][:n]
            with np.errstate(all="ignore"):
                m = np.nanmean(X, 0)
                q = np.nanquantile(X, [0.05, 0.95], axis=0)
            nm = normal_wait if key == "wtlevel_env" else np.zeros_like(t)
            for i in range(len(t)):
                rows.append(dict(response=name, panel=panel, hours_after_outage_start=float(t[i]), mean=float(m[i]),
                                 p05=float(q[0][i]), p95=float(q[1][i]), matched_normal=float(nm[i]), n=n))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------- six district normal, 21 days
def load_profile(t0, t1, kwh, edges=NORMAL_EDGES):
    """R1_common.load_profile: average charging power (MW) per half hour bin, each session's energy spread evenly."""
    dur = np.maximum(t1 - t0, 1e-6)
    r = kwh / dur  # kW
    o0, o1 = np.argsort(t0), np.argsort(t1)
    s0, s1 = t0[o0], t1[o1]
    cr0, crs0 = np.concatenate([[0], np.cumsum(r[o0])]), np.concatenate([[0], np.cumsum(r[o0] * s0)])
    cr1, crs1 = np.concatenate([[0], np.cumsum(r[o1])]), np.concatenate([[0], np.cumsum(r[o1] * s1)])
    i0, i1 = np.searchsorted(s0, edges), np.searchsorted(s1, edges)
    F = edges * cr0[i0] - crs0[i0] - (edges * cr1[i1] - crs1[i1])
    return np.diff(F) / np.diff(edges) / 1000.0


def normal_run_record(agg_bytes: bytes, ev_bytes: bytes) -> dict:
    """extract_mc21.compact: Figure 7 inputs and the utilisation factor, nodal voltage deviation and thermal loading
    ratio per district and half hour (ac_only rule of simulator_grid_mean_core.arr) of one 21 day run."""
    a0 = pd.read_csv(io.BytesIO(agg_bytes), low_memory=False,
                     usecols=["day", "day_type", "district_id", "time_bin", "uf", "num_chargers", "base_load_mw",
                              "ev_load_mw", "total_load_mw", "nvd_delta", "tlr", "nvd_valid", "tlr_valid",
                              "power_flow_mode", "base_power_flow_mode"])
    a = a0[a0.day.isin(NORMAL_DAYS)]
    g = a.groupby(["day", "time_bin"])[["base_load_mw", "ev_load_mw", "total_load_mw"]].sum().reset_index()
    prof = g.groupby("time_bin")["total_load_mw"].mean()
    wd = a[a.day_type == "weekday"]
    uf_wd = wd.groupby("district_id").uf.mean()
    b = a0[["day", "district_id", "time_bin", "uf", "num_chargers"]].copy()
    b["t"] = (b.day - 1) * 24 + b.time_bin * 0.5
    ufp = b.pivot(index="t", columns="district_id", values="uf")
    ports = b.pivot(index="t", columns="district_id", values="num_chargers").iloc[0]
    e = pd.read_csv(io.BytesIO(ev_bytes), usecols=["day", "location_kind", "start_time_h", "end_time_h", "energy_kwh"],
                    low_memory=False)
    e["t0"] = (e.day - 1) * 24 + e.start_time_h
    e["t1"] = (e.day - 1) * 24 + e.end_time_h
    loc = {k: load_profile(g_.t0.values, g_.t1.values, g_.energy_kwh.values) for k, g_ in e.groupby("location_kind")}
    d = a0.copy()
    d["h"] = (d.day - 1) * 24 + d.time_bin / 2.0
    ac = (d.power_flow_mode == "ac") & (d.base_power_flow_mode == "ac")
    d.loc[~(d.nvd_valid.astype(bool) & ac), "nvd_delta"] = np.nan
    d.loc[~(d.tlr_valid.astype(bool) & ac), "tlr"] = np.nan
    idx = np.round(d.h.values * 2).astype(int)
    ok = idx < len(NORMAL_H)
    lv = {}
    for m in ("uf", "nvd_delta", "tlr"):
        A = np.full((6, len(NORMAL_H)), np.nan)
        A[d.district_id.values[ok] - 1, idx[ok]] = d[m].values[ok]
        lv[f"lvl_{m}"] = A
    daytypes = a0.groupby("day").day_type.first()
    return dict(prof_bins=prof.index.values.astype(int), prof_total=prof.values,
                uf_wd_district=uf_wd.index.values.astype(int), uf_wd=uf_wd.values,
                uf_t=ufp.index.values.astype(float), uf_cols=ufp.columns.values.astype(int), uf=ufp.values,
                ports_cols=ports.index.values.astype(int), ports=ports.values.astype(float),
                day_index=daytypes.index.values.astype(int), day_type=daytypes.values.astype(str),
                **{f"load_{k}": v for k, v in loc.items()}, **lv)


def normal_service_record(files: dict, station_table: Path, scratch: Path) -> dict:
    """extract_mc21_service.one with archive_service.measure: connection reliability and waiting time sums per district
    on the clock grid 0 to 504 h, the served request utilisation and the loads of one 21 day run.

    The runs of 21 days keep charging, deferred and stranded events and aggregated metrics but no movement events.
    The rule for such runs: strandings are the engine's own stranded_events.csv rows, and the parking end of a
    deferred attempt is unknown, so its episode closes at once (the fallback of build_episodes). Everything else is
    the release code, called unchanged."""
    import json
    from .. import recording as RC
    from . import simulator_service as SS
    from .charging_episodes import build_episodes
    cfg = json.loads(files["config_snapshot.json"])
    ev_cols = set(RC.EPISODE_EVENT_COLUMNS) | {"station_id", "energy_needed_kwh", "requested_grid_power_kw",
                                               "available_charge_window_h", "absolute_station_arrival_h"}
    events = pd.read_csv(io.BytesIO(files["charging_events.csv"]), usecols=lambda c: c in ev_cols, low_memory=False)
    st = pd.read_csv(io.BytesIO(files["stranded_events.csv"]), low_memory=False)
    st = st[RC.STRANDING_COLUMNS] if len(st) else pd.DataFrame(columns=RC.STRANDING_COLUMNS)
    st = st.sort_values(["day", "time_h", "agent_id"], kind="mergesort")
    de = pd.read_csv(io.BytesIO(files["deferred_events.csv"]), low_memory=False)
    de = de[de.reason != "no_reachable_charger"].copy()
    att = de[de.reason != "simulation_horizon"].copy()
    att["_parking_end_h"] = np.nan
    ep = build_episodes(events[[c for c in RC.EPISODE_EVENT_COLUMNS if c in events]], att, st)
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as td:
        raw, sel = Path(td) / "raw", Path(td) / "sel"
        raw.mkdir()
        sel.mkdir()
        (raw / "charging_events.csv").write_bytes(files["charging_events.csv"])
        (raw / "aggregated_metrics.csv").write_bytes(files["aggregated_metrics.csv"])
        st.to_csv(sel / "stranded_events.csv", index=False, float_format="%.6f")
        de.to_csv(sel / "deferred_events.csv", index=False)
        ep.to_csv(sel / "charging_episodes.csv", index=False)
        res, info = SS.score_run(raw, sel, {d: [d] for d in range(1, 7)}, NORMAL_H, 0.0)
    eff = float((cfg.get("charging_parameters") or {}).get("charge_efficiency",
                (cfg.get("charging_parameters_override") or {}).get("charge_efficiency", 0.9)))
    agg = pd.read_csv(io.BytesIO(files["aggregated_metrics.csv"]), low_memory=False)
    served, _ = RC.served_utilisation(events, pd.read_csv(station_table, usecols=["station_id", "district_id", "num_chargers"]),
                                      agg, 0.5, eff)
    served = served[["day", "day_type", "district_id", "time_bin", "uf", "uf_recorded_all_requests"]]
    idx = ((served.day.to_numpy() - 1) * 48 + served.time_bin.to_numpy()).astype(int)
    U = np.full((2, 6, len(NORMAL_H)), np.nan)
    U[0, served.district_id.to_numpy() - 1, idx] = served.uf.to_numpy(float)
    U[1, served.district_id.to_numpy() - 1, idx] = served.uf_recorded_all_requests.to_numpy(float)
    a = pd.read_csv(io.BytesIO(files["aggregated_metrics.csv"]), low_memory=False,
                    usecols=["day", "district_id", "time_bin", "base_load_mw", "ev_load_mw", "total_load_mw"])
    L = np.full((3, 6, len(NORMAL_H)), np.nan)
    j = ((a.day.to_numpy() - 1) * 48 + a.time_bin.to_numpy()).astype(int)
    for i, c in enumerate(("base_load_mw", "ev_load_mw", "total_load_mw")):
        L[i, a.district_id.to_numpy() - 1, j] = a[c].to_numpy(float)
    record = dict(steps=NORMAL_H, uf_served=U[0], uf_raw=U[1], base_mw=L[0], ev_mw=L[1], total_mw=L[2],
                  **{f"D{d}_{k}": res[d][k] for d in range(1, 7) for k in SERVICE_KEYS})
    return record, info


def busiest_district_quantities(levels: list, services: list) -> dict:
    """s2_normal_six.py: per run and half hour the worst of D1, D2, D3, D5, D6, in the clock hours of the outage window
    (Monday 12:00 of day 8 to 79 h later); returns the quantities for bootstrap_trace and the window times."""
    X = {"uf": [], "rel": [], "wt": [], "nvd": [], "tlr": []}
    for z, g in zip(levels, services):
        X["uf"].append(z["lvl_uf"])
        X["nvd"].append(z["lvl_nvd_delta"])
        X["tlr"].append(z["lvl_tlr"])
        X["rel"].append([T.ratio(g[f"D{d}_rS"], g[f"D{d}_rN"]) for d in range(1, 7)])
        X["wt"].append([T.wf(g[f"D{d}_wS"], g[f"D{d}_wN"]) for d in range(1, 7)])
    X = {k: np.array(v, float) for k, v in X.items()}
    t = NORMAL_H - NORMAL_WINDOW_START
    w = (t >= -1e-9) & (t < NORMAL_WINDOW_H - 1e-9)
    Q = {}
    with np.errstate(all="ignore"):
        for k in INDICATORS:
            low = k == "rel"
            Y = X[k][:, UNITS, :][:, :, w]
            Q[f"normal.{k}"] = ((np.nanmin if low else np.nanmax)(Y, 1), low)
    return Q, NORMAL_H[w] - NORMAL_WINDOW_START


def _week_slice(arr):
    """R1_common.week_slice with the analysed week of the 21 day runs (days 8 to 14)."""
    c = 0.5 * (NORMAL_EDGES[:-1] + NORMAL_EDGES[1:])
    m = (c >= NORMAL_WEEK[0]) & (c < NORMAL_WEEK[1])
    return c[m], arr[m]


def _p05_p95(a):
    return np.percentile(a, 5, axis=0), np.percentile(a, 95, axis=0)


def normal_figure_values(levels: list, published_trace: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """Values and band curves of the six district normal operation figure: the printed builder normal_v2.n6a_v2 with
    the analysed week of the 21 day runs and the 5th to 95th percentile band (build_fig7_mc21.py, variant p05p95).

    published_trace: the published daily trace with columns h and norm (normal_data.tang_trace)."""
    T0, T1 = NORMAL_WEEK
    runs = []
    for z in levels:
        runs.append(dict(load_loc={k: z[f"load_{k}"] for k in ("home", "work", "public")},
                         uf=pd.DataFrame(z["uf"], index=z["uf_t"], columns=z["uf_cols"]),
                         ports=pd.Series(z["ports"], index=z["ports_cols"]),
                         prof=pd.DataFrame({"total_load_mw": z["prof_total"]}, index=z["prof_bins"]),
                         uf_wd=pd.Series(z["uf_wd"], index=z["uf_wd_district"])))
    curves = []
    values = {}
    peaks = {}
    for kind in ("home", "work", "public"):
        arrs = []
        for s in runs:
            d = s["load_loc"]
            a = d.get(kind, np.zeros_like(next(iter(d.values()))))
            arrs.append(_week_slice(a)[1] * 1000.0 / NEV_SIX)
        t = _week_slice(next(iter(runs[0]["load_loc"].values())))[0]
        a = np.vstack(arrs)
        lo, hi = _p05_p95(a)
        m = a.mean(0)
        peaks[kind] = float(np.nanmax(m))
        for i in range(len(t)):
            curves.append(dict(panel=f"charging_power_per_ev_kw_{kind}", hour=float(t[i]), mean=float(m[i]),
                               p05=float(lo[i]), p95=float(hi[i])))
    arrs = []
    for s in runs:
        u = s["uf"]
        u = u[(u.index >= T0) & (u.index < T1)]
        w = s["ports"].reindex(u.columns).astype(float)
        arrs.append((u * w).sum(1).values / w.sum())
    a = np.vstack(arrs)
    lo, hi = _p05_p95(a)
    t, m = u.index.values + 0.25, a.mean(0)
    for i in range(len(t)):
        curves.append(dict(panel="network_utilisation_factor", hour=float(t[i]), mean=float(m[i]), p05=float(lo[i]),
                           p95=float(hi[i])))
    day = ((t - T0) // 24).astype(int)
    values["network_uf_daily_max_of_mean"] = {DAYNAME[d]: float(m[day == d].max()) for d in range(7)}
    tg = published_trace
    C = np.vstack([(s["prof"].total_load_mw / s["prof"].total_load_mw.mean()).values for s in runs])
    h = np.arange(C.shape[1]) * 0.5
    m = C.mean(0)
    lo, hi = _p05_p95(C)
    r = float(np.corrcoef(m[:len(tg)], tg.norm.values)[0, 1])
    rr = [float(np.corrcoef(c[:len(tg)], tg.norm.values)[0, 1]) for c in C]
    mad = float(np.mean(np.abs(m[:len(tg)] - tg.norm.values)))
    values.update(r=r, r_lo=min(rr), r_hi=max(rr), mad=mad, peak_h=float(h[m.argmax()]), peak=float(m.max()),
                  trough_h=float(h[m.argmin()]), trough=float(m.min()), t_peak_h=float(tg.h[tg.norm.idxmax()]),
                  t_peak=float(tg.norm.max()), t_trough_h=float(tg.h[tg.norm.idxmin()]), t_trough=float(tg.norm.min()))
    for i in range(len(h)):
        curves.append(dict(panel="daily_load_shape_relative_to_daily_mean", hour=float(h[i]), mean=float(m[i]),
                           p05=float(lo[i]), p95=float(hi[i])))
    values["district_weekday_uf_mean"] = {str(d): float(np.asarray([s["uf_wd"][d] for s in runs], float).mean())
                                          for d in range(1, 7)}
    values["peak_charging_kw_per_ev"] = peaks
    values["n_runs"] = len(runs)
    return values, pd.DataFrame(curves)


def network_busiest_half_hour(curves: dict) -> dict:
    """v19 s1_values_v19.case_block, moment 'network_peak': the half hour with the highest mean utilisation factor
    over the runs; all five indicators at that half hour, mean over runs with the 5th and 95th percentile and the
    lowest and highest run. curves: runs x half hours of the analysed week, keys uf, rel, wt, nvd, tlr."""
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    with np.errstate(all="ignore"):
        jn = int(np.nanargmax(np.nanmean(curves["uf"], 0)))
    out = dict(half_hour_index=jn, day=days[jn // 48], clock=f"{(jn % 48) // 2:02d}:{30 * (jn % 2):02d}")
    for k in INDICATORS:
        out[k] = run_summary(curves[k][:, jn])
    return out


def six_district_network_curves(levels: list, services: list) -> dict:
    """c1_values.load_six (v12) for the network curves of the analysed week, days 8 to 14."""
    m = (NORMAL_H >= NORMAL_WEEK[0]) & (NORMAL_H < NORMAL_WEEK[1])
    R = {k: [] for k in ("uf_d", "rS", "rN", "wS", "wN", "nvd_d", "tlr_d")}
    p = None
    for z, g in zip(levels, services):
        if list(z["day_type"][7:12]) != ["weekday"] * 5 or list(z["day_type"][12:14]) != ["saturday", "sunday"]:
            raise ValueError("The analysed week of a 21 day run is not Monday to Sunday")
        if list(z["uf_cols"]) != [1, 2, 3, 4, 5, 6] or not np.array_equal(g["steps"], NORMAL_H):
            raise ValueError("A 21 day run record has another district list or time grid")
        pp = pd.Series(z["ports"], index=z["ports_cols"]).reindex([1, 2, 3, 4, 5, 6]).to_numpy(float)
        if p is not None and not np.array_equal(p, pp):
            raise ValueError("The charging points per district differ between runs")
        p = pp
        R["uf_d"].append(z["uf"][m].T)
        for k in ("rS", "rN", "wS", "wN"):
            R[k].append(np.array([g[f"D{d}_{k}"][m] for d in range(1, 7)]))
        R["nvd_d"].append(z["lvl_nvd_delta"][:, m])
        R["tlr_d"].append(z["lvl_tlr"][:, m])
    R = {k: np.array(v, float) for k, v in R.items()}
    with np.errstate(all="ignore"):
        uf = (R["uf_d"] * p[None, :, None]).sum(1) / p.sum()
        nvd, tlr = np.nanmax(R["nvd_d"], 1), np.nanmax(R["tlr_d"], 1)
    Sr, Nr, Sw, Nw = R["rS"].sum(1), R["rN"].sum(1), R["wS"].sum(1), R["wN"].sum(1)
    with np.errstate(all="ignore"):
        return dict(uf=uf, rel=T.ratio(Sr, Nr), wt=T.wf(Sw, Nw), nvd=nvd, tlr=tlr)


# ---------------------------------------------------------------------------------------------- Berlin normal, 10 runs
BERLIN_WEEK = (48.0, 216.0)                  # days 3 to 9


def berlin_network_curves(run_dirs: list, service_records: list) -> dict:
    """c1_values.load_berlin (v12): whole city curves of the analysed week, days 3 to 9.

    run_dirs: run folders with aggregated_metrics.csv.gz (utilisation of the charging requests that obtain a charger);
    service_records: per run city sums on the clock grid 0 to 336 h (keys rSD, rN, wSD, wND)."""
    hgrid = np.arange(BERLIN_WEEK[0], BERLIN_WEEK[1], 0.5)
    R = {k: [] for k in ("uf", "nvd", "tlr", "Sr", "Nr", "Sw", "Nw")}
    areas = None
    for run, sv in zip(run_dirs, service_records):
        a = pd.read_csv(Path(run) / "aggregated_metrics.csv.gz",
                        usecols=["day", "day_type", "district_id", "time_bin", "uf", "num_chargers", "nvd_delta", "tlr"])
        a["h"] = (a.day - 1) * 24 + a.time_bin / 2.0
        a = a[(a.h >= BERLIN_WEEK[0]) & (a.h < BERLIN_WEEK[1])]
        if set(a[a.day.between(3, 7)].day_type) != {"weekday"} or set(a[a.day.between(8, 9)].day_type) != {"weekend"}:
            raise ValueError(f"The analysed week of {run} is not Monday to Sunday")
        U = a.pivot(index="h", columns="district_id", values="uf").reindex(hgrid)
        if areas is not None and list(U.columns) != areas:
            raise ValueError("The planning areas differ between Berlin runs")
        areas = list(U.columns)
        g = a.assign(uo=a.uf * a.num_chargers).groupby("h")[["uo", "num_chargers"]].sum().reindex(hgrid)
        R["uf"].append((g.uo / g.num_chargers).to_numpy())
        R["nvd"].append(a.assign(v=a.nvd_delta.where(a.nvd_delta < 0.99)).groupby("h").v.max().reindex(hgrid).to_numpy())
        R["tlr"].append(a.groupby("h").tlr.max().reindex(hgrid).to_numpy())
        R["Sr"].append(sv["rSD"][96:432])
        R["Nr"].append(sv["rN"][96:432])
        R["Sw"].append(sv["wSD"][96:432])
        R["Nw"].append(sv["wND"][96:432])
    R = {k: np.array(v, float) for k, v in R.items()}
    with np.errstate(all="ignore"):
        return dict(uf=R["uf"], rel=T.ratio(R["Sr"], R["Nr"]), wt=T.wf(R["Sw"], R["Nw"]), nvd=R["nvd"], tlr=R["tlr"])


def _berlin_attempts(ev, de, st):
    """d1_berlin_diag.attempts_kept: charging_episodes._attempts with the first attempt kind and whether the car moved
    to another public charger than the one chosen first."""
    from . import charging_episodes as CE
    parts = []
    day = CE._num(ev, "day")
    start = CE._num(ev, "start_time_h")
    request = CE._num(ev, "requested_start_time_h").fillna(start)
    service = CE._num(ev, "service_start_time_h").fillna(start)
    rerouted = pd.Series(False, index=ev.index)
    moved = ev["original_station_id"].notna() & ev["final_station_id"].notna() & (ev["original_station_id"] != ev["final_station_id"])
    rerouted |= moved
    qpos = CE._num(ev, "queue_wait_h", 0.0).fillna(0.0) > 1e-9
    immediate = ~qpos & ~rerouted
    private = ev["location_kind"].astype(str).isin(["home", "work"])
    request = request.where(~private, service)
    parts.append(pd.DataFrame({
        "agent_id": ev["agent_id"].astype(int), "day": day.astype(int), "t": (day - 1) * 24.0 + request,
        "t_connect": (day - 1) * 24.0 + service, "stop_end": np.nan, "district_id": CE._num(ev, "district_id"),
        "success": True, "immediate": immediate.to_numpy(),
        "outcome": np.where(immediate, "immediate", np.where(rerouted, "rerouted", "queued")),
        "kind": ev["location_kind"].astype(str).to_numpy(), "moved": moved.to_numpy(), "qpos": qpos.to_numpy()}))
    for frame, private in ((de, False), (st, True)):
        if frame is None or not len(frame):
            continue
        f = frame[frame["reason"].isin(CE.PRIVATE_BLOCK_REASONS)] if private else frame
        if not len(f):
            continue
        d = CE._num(f, "day")
        t = (d - 1) * 24.0 + CE._num(f, "requested_start_time_h").fillna(CE._num(f, "time_h"))
        parts.append(pd.DataFrame({
            "agent_id": f["agent_id"].astype(int), "day": d.astype(int), "t": t, "t_connect": np.nan,
            "stop_end": (d - 1) * 24.0 + CE._num(f, "_parking_end_h"), "district_id": CE._num(f, "district_id"),
            "success": False, "immediate": False, "outcome": f["reason"].astype(str).to_numpy(),
            "kind": "public_failed", "moved": False, "qpos": False}))
    a = pd.concat(parts, ignore_index=True)
    return a.sort_values(["agent_id", "t", "success"], kind="mergesort").reset_index(drop=True)


def _berlin_episodes(a):
    """d1_berlin_diag.episodes_kept: the build_episodes loop, unchanged, with the first attempt kept."""
    from . import charging_episodes as CE
    rows = []
    for agent_id, g in a.groupby("agent_id", sort=False):
        e = None
        for r in g.itertuples(index=False):
            if e is not None and r.t > e["stop_end"] + 1e-9:
                rows.append(e)
                e = None
            if e is None:
                stop_end = r.stop_end if (not r.success and np.isfinite(r.stop_end)) else r.t + CE.FALLBACK_STOP_H
                e = {"agent_id": int(agent_id), "day": int(r.day), "start_h": float(r.t), "district_id": r.district_id,
                     "first_attempt": str(r.outcome), "first_attempt_success": bool(r.success and r.immediate),
                     "attempts": 0, "connected": False, "connect_h": np.nan, "stop_end": float(stop_end),
                     "first_kind": r.kind, "first_moved": bool(r.moved), "first_qpos": bool(r.qpos), "conn_kind": None,
                     "conn_moved": False, "conn_qpos": False}
            e["attempts"] += 1
            if r.success:
                e["connected"] = True
                e["connect_h"] = float(r.t_connect)
                e["conn_kind"] = r.kind
                e["conn_moved"] = bool(r.moved)
                e["conn_qpos"] = bool(r.qpos)
                rows.append(e)
                e = None
        if e is not None:
            rows.append(e)
    ep = pd.DataFrame(rows)
    ep["waiting_time_min"] = np.where(ep["connected"], (ep["connect_h"] - ep["start_h"]) * 60.0, np.nan)
    ep["unserved"] = ~ep["connected"]
    return ep


def _piece_sums(a, b, base, groups, steps):
    """d1_berlin_diag.piece_sums: sparse form of the piece matrix of score_run (same conditions)."""
    s0, n = steps[0], len(steps)
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    base = np.asarray(base, float)
    ok = np.isfinite(a) & np.isfinite(b)
    klo = np.full(len(a), 0, int)
    khi = np.full(len(a), -1, int)
    klo[ok] = np.floor((a[ok] - s0) / 0.5 - 1.0).astype(int)
    khi[ok] = np.floor((b[ok] - s0) / 0.5).astype(int) + 1
    klo = np.clip(klo, 0, None)
    khi = np.clip(khi, None, n - 1)
    cnt = np.where(khi >= klo, khi - klo + 1, 0)
    idx = np.repeat(np.arange(len(a)), cnt)
    k = np.repeat(klo, cnt) + (np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt))
    e = steps[k] + 0.5
    on = (a[idx] < e) & (b[idx] >= steps[k])
    v = base[idx] + 60.0 * (np.minimum(b[idx], e) - a[idx])
    out = {}
    for u, m in groups.items():
        sel = on & m[idx]
        out[u] = (np.bincount(k[sel], weights=v[sel], minlength=n), np.bincount(k[sel], minlength=n).astype(float))
    return out


def _berlin_city_service(ep, ce, de, st, areas, steps, t0):
    """d1_berlin_diag.score_components for the whole city: score_run of the release, plus the counting of normal
    operation in the normal operation table: a public session whose car drove straight to a free charger chosen before
    departure counts as a successful initial attempt (rSD), and the drive from the stop to the charger counts as
    waiting only when the car drove to another charger than the nearest (wSD, wND)."""
    from . import simulator_service as SS
    STEPS = np.asarray(steps, float)
    rel = lambda x: np.asarray(x, float) - t0  # noqa: E731
    edges = np.append(STEPS, STEPS[-1] + 0.5)
    ce = ce.copy()
    for col in ("queue_wait_h", "reroute_travel_time_h"):
        ce[col] = pd.to_numeric(ce[col], errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
    ce["t"] = (ce.day - 1) * 24.0 + ce.service_start_time_h.fillna(ce.start_time_h)
    ce["qrr"] = ce.queue_wait_h + ce.reroute_travel_time_h
    ce["qrrD"] = ce.queue_wait_h + np.where(ce.moved, ce.reroute_travel_time_h, 0.0)
    de = de[de.reason != "simulation_horizon"].copy()
    d0 = (de.day - 1) * 24.0
    de["t"] = d0 + de.requested_start_time_h.fillna(de.time_h)
    de["end"] = np.maximum(d0 + de.service_start_time_h.fillna(de.station_arrival_time_h + de.queue_wait_h.fillna(0.0))
                           .fillna(de.time_h), de.t)
    s0 = st[(~st.reason.isin(SS.PRIV)) & (st.soc_percent <= 0.5)].copy()
    s0["ts"] = (s0.day - 1) * 24.0 + s0.time_h
    s0 = s0.sort_values(["agent_id", "ts"]).reset_index(drop=True)
    s0["T"] = [np.random.default_rng([20261028, int(a), int(d)]).uniform(15.0, 60.0) for a, d in zip(s0.agent_id, s0.day)]
    ep = ep.sort_values(["agent_id", "start_h"]).reset_index(drop=True)
    ep["eid"] = np.arange(len(ep))
    ep["next_start"] = ep.groupby("agent_id").start_h.shift(-1).fillna(np.inf)
    a = pd.merge_asof(de.sort_values("t"), ep[["agent_id", "start_h", "eid", "next_start"]].sort_values("start_h"),
                      left_on="t", right_on="start_h", by="agent_id", direction="backward")
    a = a[a.t < a.next_start]
    gu = a.groupby("eid").end.max()
    ep["giveup"] = gu.reindex(ep.eid).to_numpy()
    ep["giveup"] = np.fmax(ep.giveup.fillna(ep.start_h), ep.start_h)
    s0["prev_s"] = s0.groupby("agent_id").ts.shift()
    lp = pd.merge_asof(s0[["agent_id", "ts"]].assign(tq=s0.ts - 1e-6).reset_index().sort_values("tq"),
                       ce[["agent_id", "t"]].sort_values("t"), left_on="tq", right_on="t", by="agent_id",
                       direction="backward").set_index("index").t
    s0["lo"] = pd.Series(np.fmax(lp.reindex(s0.index).to_numpy(float), s0.prev_s.to_numpy(float))).fillna(-np.inf)
    last = pd.merge_asof(s0[["agent_id", "ts"]].reset_index().sort_values("ts"),
                         ep[["agent_id", "start_h", "eid"]].sort_values("start_h"), left_on="ts", right_on="start_h",
                         by="agent_id", direction="backward", allow_exact_matches=False).set_index("index")
    s0["eid"] = last.eid.reindex(s0.index)
    e_last = ep.set_index("eid").reindex(s0.eid.fillna(-1).astype(int).to_numpy())
    chain = (s0.eid.notna().to_numpy() & (e_last.start_h.to_numpy() > s0.lo.to_numpy())
             & ~(e_last.connected.fillna(False).astype(bool).to_numpy() & (e_last.connect_h.to_numpy() <= s0.ts.to_numpy())))
    a1 = np.where(chain, e_last.start_h.to_numpy(), np.nan)
    g = np.where(chain, np.minimum(e_last.giveup.to_numpy(), s0.ts.to_numpy()), np.nan)
    search_min = np.where(chain, 60.0 * (g - a1), 0.0)
    sdist = np.where(chain, e_last.district_id.to_numpy(), s0.district_id.to_numpy())

    def piece_matrix(a_, b_, base):
        a_, b_, base = (np.asarray(x, float)[:, None] for x in (a_, b_, base))
        s, e = STEPS[None, :], STEPS[None, :] + 0.5
        on = (a_ < e) & (b_ >= s)
        return np.where(on, base + 60.0 * (np.minimum(b_, e) - a_), np.nan)

    m1 = piece_matrix(rel(np.where(chain, a1, np.inf)), rel(np.where(chain, g, -np.inf)), np.zeros(len(s0)))
    m2 = piece_matrix(rel(s0.ts), rel(s0.ts + s0["T"] / 60.0), np.zeros(len(s0)) + search_min)
    with np.errstate(invalid="ignore"):
        st_mat = np.fmax(m1, m2)
    tow = piece_matrix(rel(s0.ts), rel(s0.ts + s0["T"] / 60.0), np.zeros(len(s0)))
    cd = ce.district_id.to_numpy()
    ed = ep.district_id.to_numpy()
    inu_c = np.isin(cd, areas)
    res = {}
    for tagq, col in (("", "qrr"), ("D", "qrrD")):
        wv = (ce[col] > 0).to_numpy()
        x = ce[wv]
        ps = _piece_sums(rel(x.t - x[col]), rel(x.t), np.zeros(len(x)), {"u": inu_c[wv]}, STEPS)["u"]
        z3 = np.histogram(rel(ce.t.to_numpy()[~wv & inu_c]), edges)[0].astype(float)
        res["wS_ev" + tagq], res["wN_ev" + tagq], res["wN_zero" + tagq] = ps[0], ps[1], z3
    ins = np.isin(sdist, areas)
    sm = st_mat[ins]
    res["wS_strand"] = np.nansum(sm, 0)
    res["wN_strand"] = np.isfinite(sm).sum(0).astype(float)
    res["tow_n"] = np.isfinite(tow[ins]).sum(0).astype(float)
    ine = np.isin(ed, areas)
    h = lambda m, w=None: np.histogram(rel(ep.start_h.to_numpy()[m]), edges, weights=None if w is None else np.asarray(w, float)[m])[0].astype(float)  # noqa: E731
    res["ep_n"] = h(ine)
    res["ep_s"] = h(ine, ep.first_attempt_success.to_numpy(float))
    fa = ep.first_attempt.to_numpy()
    res["ep_moved_free"] = h(ine & (fa == "rerouted") & ~ep.first_qpos.to_numpy())
    res["wS"] = res["wS_ev"] + res["wS_strand"]
    res["wN"] = res["wN_ev"] + res["wN_zero"] + res["wN_strand"]
    res["rN"] = res["ep_n"] + res["tow_n"]
    res["rS"] = res["ep_s"]
    res["wSD"] = res["wS_evD"] + res["wS_strand"]
    res["wND"] = res["wN_evD"] + res["wN_zeroD"] + res["wN_strand"]
    res["rSD"] = res["ep_s"] + res["ep_moved_free"]
    return res, dict(n_strand=int(len(s0)), n_chain=int(chain.sum()))


def berlin_service_record(run_dir: Path, scratch: Path) -> tuple[dict, dict]:
    """d1_berlin_diag.load_run and run_one for the whole city on the clock grid 0 to 336 h of one Berlin normal run.

    The run folder holds charging_events.csv.gz, deferred_events.csv(.gz), stranded_events.csv and
    movement_events_slim.csv.gz (or movement_events.csv.gz)."""
    from .. import recording as RC
    run_dir = Path(run_dir)
    st = pd.read_csv(run_dir / "stranded_events.csv", low_memory=False)
    st = (st[RC.STRANDING_COLUMNS] if len(st) else pd.DataFrame(columns=RC.STRANDING_COLUMNS)).sort_values(
        ["day", "time_h", "agent_id"], kind="mergesort")
    dpath = run_dir / "deferred_events.csv.gz" if (run_dir / "deferred_events.csv.gz").exists() else run_dir / "deferred_events.csv"
    de_all = pd.read_csv(dpath, low_memory=False)
    de = de_all[de_all.reason != "no_reachable_charger"].copy()
    evcols = set(RC.EPISODE_EVENT_COLUMNS) | {"station_id", "reroute_travel_time_h", "physical_reroute_h",
                                              "reroute_distance_km", "secondary_search_retry", "layer", "location_kind"}
    ev = pd.read_csv(run_dir / "charging_events.csv.gz", usecols=lambda c: c in evcols, low_memory=False)
    movement = run_dir / "movement_events_slim.csv.gz"
    if not movement.exists():
        movement = run_dir / "movement_events.csv.gz"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as td:
        raw = Path(td) / "raw"
        raw.mkdir()
        (raw / "movement_events.csv.gz").symlink_to(movement.resolve())
        att = RC.prepare_episode_attempts(raw, de)
    a = _berlin_attempts(ev, att, st)
    ep = _berlin_episodes(a)
    ce = ev[["agent_id", "day", "district_id", "location_kind", "service_start_time_h", "start_time_h", "queue_wait_h",
             "reroute_travel_time_h"]].copy()
    ce["moved"] = (ev["original_station_id"].notna() & ev["final_station_id"].notna()
                   & (ev["original_station_id"] != ev["final_station_id"])).to_numpy()
    areas = sorted(int(x) for x in pd.unique(ce.district_id.dropna()) if int(x) > 0)
    # the same CSV round trips as the release pipeline: strandings with float_format %.6f, episodes and deferrals as text
    st6 = pd.read_csv(io.StringIO(st.to_csv(index=False, float_format="%.6f")), low_memory=False)
    epc = pd.read_csv(io.StringIO(ep.to_csv(index=False)), low_memory=False)
    dec = pd.read_csv(io.StringIO(de.to_csv(index=False)), low_memory=False)
    steps = np.arange(0.0, 336.0, 0.5)
    res, info = _berlin_city_service(epc, ce, dec, st6, areas, steps, 0.0)
    info["planning_areas"] = len(areas)
    return dict(steps=steps, **{k: res[k] for k in ("rS", "rSD", "rN", "wS", "wN", "wSD", "wND", "tow_n")}), info
