"""v9 normal operation figures: data (dev44 normal runs only, no simulation).

Six district case: R__normal__s{42, 100042, ..., 900042} (10 random replications, engine 1.1.0.dev44,
    EVCN_RUNPACK_20261003/runs). Analysed week = simulation days 3 to 9 (Monday to Sunday), days 1 and 2 warm up.
    aggregated_metrics.csv  -> total system load (base load plus EV charging load, MW) per day and half hour, public
                               utilisation factor (UF) per district and half hour
    results/episodes/*.v2   -> charging requests (dashboard method): connection reliability R_conn = share of first
                               attempts that plug in, waiting time from first attempt to plug in (connected requests)
    charging_events.csv.gz  -> public sessions per station and district
Berlin: BE__normal__s{...} (10 random replications, dev44) through data/berlin_partE1_view (seeds 42, 100042, 200042
    are the dev44 Berlin campaign runs, the other 7 the Part E normal runs).
    aggregated_metrics.csv.gz -> public UF per planning area; episodes -> city R_conn and waiting.
Tang et al. 2023 trace: digitised average day total system load (base plus EV, six buses) from
    <original_project_drive>/.../outage_validation_LS1_20260711/QoS_2023_tang/ev_network_data.json (read only). This is the same
    reconstruction as the black line of fig_shape_consistency_chrono_v7 in the submitted paper (values identical).
Berlin 2030: engine dev38 (one run, dev38vs_2030_normal_full), daily energy from OFFICIAL_DAILY_ENERGY.csv in the original project folder.

Cache: figures_v9/normal/_cache/normal_data.pkl
Usage: python normal_data.py
"""
from __future__ import annotations

import json
import pickle
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PACK = Path("<original_home>/EVCN_RUNS/EVCN_RUNPACK_20261003")
BERV = ROOT / "data/berlin_partE1_view"
OUT = ROOT / "figures_v9/normal"
CACHE = OUT / "_cache"
SEEDS = [42, 100042, 200042, 300042, 400042, 500042, 600042, 700042, 800042, 900042]
DAYS = list(range(3, 10))
T0, T1 = 48.0, 216.0          # analysed week in absolute simulation hours
DATA_ROOT = Path("<original_project_folder>")
TANG_JSON = (DATA_ROOT / "PhD_Thesis_Papers_20260531/EVCN_Simulator_Paper_20260618 2/outage_validation/"
             "outage_validation_LS1_20260711/QoS_2023_tang/ev_network_data.json")
DEV38 = (DATA_ROOT / "SIMULATOR_ENGINE4_ROLLBACK_v1_20260910/05_evidence/host_b_official_results_20260912/"
         "OFFICIAL_RESULTS_BERLIN_TODAY_AND_2030_dev38vs_20260912/OFFICIAL_RESULTS_BERLIN_TODAY_AND_2030_dev38vs_20260912")


def tang_trace():
    j = json.loads(TANG_JSON.read_text())

    def arr(d, i):
        x = d[str(i)]
        return np.array([x[str(b)] for b in sorted(int(k) for k in x)], float)
    nb = min(min(len(j["base_load_per_district"][str(i)]) for i in range(6)),
             min(len(j["ev_load_per_district"][str(i)]) for i in range(6)))
    base = np.array([arr(j["base_load_per_district"], i)[:nb] for i in range(6)]).sum(0)
    ev = np.array([arr(j["ev_load_per_district"], i)[:nb] for i in range(6)]).sum(0)
    tot = base + ev
    return pd.DataFrame({"h": np.arange(nb) * 0.5, "base": base, "ev": ev, "total": tot, "norm": tot / tot.mean()})


def six_run(seed):
    r = f"R__normal__s{seed}"
    d = PACK / "runs" / r
    eng = json.loads((d / "ENGINE_IDENTITY.json").read_text())["engine"]
    a = pd.read_csv(d / "aggregated_metrics.csv", usecols=["day", "day_type", "district_id", "time_bin", "uf",
                                                           "num_chargers", "base_load_mw", "ev_load_mw", "total_load_mw"])
    a = a[a.day.isin(DAYS)]
    g = a.groupby(["day", "time_bin"])[["base_load_mw", "ev_load_mw", "total_load_mw"]].sum().reset_index()
    g["day_type"] = g.day.map(a.groupby("day").day_type.first())
    prof = {}
    for key, sel in (("all", g), ("weekday", g[g.day_type == "weekday"])):
        p = sel.groupby("time_bin")[["base_load_mw", "ev_load_mw", "total_load_mw"]].mean()
        prof[key] = p
    wd = a[a.day_type == "weekday"]
    uf_wd = wd.groupby("district_id").uf.mean()
    uf_wk = a.groupby("district_id").uf.mean()
    uf_pk = wd.groupby(["day", "district_id"]).uf.max().groupby("district_id").mean()
    wd_net = wd.assign(w=wd.uf * wd.num_chargers).groupby(["day", "time_bin"]).agg(w=("w", "sum"), p=("num_chargers", "sum"))
    net_wd = float((wd_net.w / wd_net.p).mean())
    net_pk = float((wd_net.w / wd_net.p).groupby("day").max().mean())
    ports = a.groupby("district_id").num_chargers.first()
    e = pd.read_csv(PACK / "results/episodes" / f"{r}.v2.csv.gz",
                    usecols=["start_h", "district_id", "first_attempt_success", "connected", "waiting_time_min"])
    e = e[(e.start_h >= T0) & (e.start_h < T1)]
    e["fs"] = e.first_attempt_success.astype(bool)
    e["cn"] = e.connected.astype(bool)
    rq = e.groupby("district_id").agg(req=("fs", "size"), ok=("fs", "sum"))
    wt = e[e.cn].groupby("district_id").waiting_time_min.agg(["mean", "sum", "size"])
    city = dict(req=len(e), ok=int(e.fs.sum()), wt_mean=float(e[e.cn].waiting_time_min.mean()),
                wt_p95=float(e[e.cn].waiting_time_min.quantile(0.95)), unserved=int((~e.cn).sum()))
    ev = pd.read_csv(d / "charging_events.csv.gz", usecols=["day", "district_id", "station_id", "location_kind",
                                                             "energy_kwh"])
    ev = ev[ev.day.isin(DAYS) & (ev.location_kind == "public")]
    st = ev.groupby("station_id").size()
    sd = ev.groupby("district_id").agg(sess=("energy_kwh", "size"), mwh=("energy_kwh", "sum"))
    sd["mwh"] /= 1000.0
    return dict(run=r, engine=eng, prof=prof, uf_wd=uf_wd, uf_wk=uf_wk, uf_pk=uf_pk, net_wd=net_wd, net_pk=net_pk, ports=ports, rq=rq, wt=wt, city=city,
                st_sessions=st, d_sessions=sd)


def berlin_run(seed):
    r = f"BE__normal__s{seed}"
    d = BERV / "runs" / r
    eng = json.loads((d / "ENGINE_IDENTITY.json").read_text())["engine"]
    a = pd.read_csv(d / "aggregated_metrics.csv.gz", usecols=["day", "day_type", "district_id", "time_bin", "uf",
                                                              "num_chargers", "ev_load_mw"])
    a = a[a.day.isin(DAYS)]
    wd = a[a.day_type == "weekday"]
    uf_wd = wd.groupby("district_id").uf.mean()
    ports = a.groupby("district_id").num_chargers.first()
    e = pd.read_csv(BERV / "results/episodes" / f"{r}.v2.csv.gz",
                    usecols=["start_h", "district_id", "first_attempt_success", "connected", "waiting_time_min"])
    e = e[(e.start_h >= T0) & (e.start_h < T1)]
    fs, cn = e.first_attempt_success.astype(bool), e.connected.astype(bool)
    rq = pd.DataFrame({"req": e.groupby("district_id").size(), "ok": fs.groupby(e.district_id).sum()})
    city = dict(req=len(e), ok=int(fs.sum()), wt_mean=float(e[cn].waiting_time_min.mean()),
                wt_p95=float(e[cn].waiting_time_min.quantile(0.95)), unserved=int((~cn).sum()))
    return dict(run=r, engine=eng, uf_wd=uf_wd, ports=ports, rq=rq, city=city)


def dev38_energy():
    """W20 rebuild (23 Nov 2026): the paper's single dev38 run is replaced by the 10 W20 runs per horizon (rows = run-days of
    the analysed week, days 3-9; same location groups); the run labels are kept so the drawing code is unchanged."""
    w = pd.read_csv("<original_home>/EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123/out/fig8_berlin_daily_energy_w20.csv")
    w = w[w.simulation_day.isin(DAYS)]
    t = pd.DataFrame({"run": np.where(w.horizon == "2030", "Berlin 2030 normal", "Berlin today normal"), "day": w.simulation_day,
                      "energy_home_MWh": w.home_mwh, "energy_work_MWh": w.work_mwh, "energy_public_MWh": w.public_mwh})
    t["total"] = t.energy_home_MWh + t.energy_public_MWh + t.energy_work_MWh
    return t.reset_index(drop=True)


def dev38_energy_paper():
    t = pd.read_csv(DEV38 / "OFFICIAL_DAILY_ENERGY.csv")
    t["total"] = t.energy_home_MWh + t.energy_public_MWh + t.energy_work_MWh
    t = t[t.day.isin(DAYS) & t.run.str.contains("normal")]
    return t


def build():
    f = CACHE / "normal_data.pkl"
    if f.exists():
        return pickle.loads(f.read_bytes())
    CACHE.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(5) as ex:
        six = list(ex.map(six_run, SEEDS))
        ber = list(ex.map(berlin_run, SEEDS))
    D = dict(six=six, ber=ber, tang=tang_trace(), dev38=dev38_energy())
    f.write_bytes(pickle.dumps(D))
    return D


if __name__ == "__main__":
    D = build()
    print({s["engine"] for s in D["six"]}, {s["engine"] for s in D["ber"]})
    tg = D["tang"]
    curves = np.vstack([(s["prof"]["all"].total_load_mw / s["prof"]["all"].total_load_mw.mean()).values for s in D["six"]])
    m = curves.mean(0)
    print("tang bins", len(tg), "r(all days) =", np.corrcoef(m[:len(tg)], tg.norm)[0, 1].round(3))
    print("our peak h", m.argmax() * 0.5, "trough h", m.argmin() * 0.5, "tang peak", tg.norm.idxmax() * 0.5,
          "trough", tg.norm.idxmin() * 0.5)
    print(D["dev38"].groupby("run").total.agg(["mean", "min", "max"]))
