"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

import evcnfig as E

T0, T1 = 48.0, 216.0  # production week
EDGES = np.arange(0.0, 240.0 + 0.5, 0.5)  # half-hour bins over 10 days


def ev_path(run):
    root = E.BER / "runs" if run.startswith("BE__") else E.MAC / "runs"
    p = root / run / "charging_events.csv.gz"
    return p if p.exists() else root / run / "charging_events.csv"


def read_ev(run):
    e = pd.read_csv(ev_path(run), usecols=["day", "district_id", "location_kind", "layer", "start_time_h", "end_time_h",
                                           "energy_kwh", "queue_wait_h"], low_memory=False)
    e["t0"] = (e.day - 1) * 24 + e.start_time_h
    e["t1"] = (e.day - 1) * 24 + e.end_time_h
    return e


def load_profile(t0, t1, kwh, edges=EDGES):
    """Average charging power [MW] per bin, spreading each session's energy uniformly over [t0, t1]."""
    dur = np.maximum(t1 - t0, 1e-6)
    r = kwh / dur  # kW
    o0, o1 = np.argsort(t0), np.argsort(t1)
    s0, s1 = t0[o0], t1[o1]
    cr0, crs0 = np.concatenate([[0], np.cumsum(r[o0])]), np.concatenate([[0], np.cumsum(r[o0] * s0)])
    cr1, crs1 = np.concatenate([[0], np.cumsum(r[o1])]), np.concatenate([[0], np.cumsum(r[o1] * s1)])
    i0, i1 = np.searchsorted(s0, edges), np.searchsorted(s1, edges)
    F = edges * cr0[i0] - crs0[i0] - (edges * cr1[i1] - crs1[i1])  # cumulative kWh delivered by time edge
    return np.diff(F) / np.diff(edges) / 1000.0  # MW


def summarise(run):
    f = E.CACHE / f"R1_{run}.pkl"
    if f.exists():
        return pickle.load(open(f, "rb"))
    ev = read_ev(run)
    out = {"run": run}
    out["load_loc"] = {k: load_profile(g.t0.values, g.t1.values, g.energy_kwh.values)
                       for k, g in ev.groupby("location_kind")}
    out["load_layer"] = {k: load_profile(g.t0.values, g.t1.values, g.energy_kwh.values) for k, g in ev.groupby("layer")}
    out["energy_day_layer"] = ev.groupby(["day", "layer"]).energy_kwh.sum().unstack(fill_value=0) / 1000.0  # MWh
    out["sessions_day_layer"] = ev.groupby(["day", "layer"]).size().unstack(fill_value=0)
    pub = ev[ev.location_kind == "public"]
    out["pub_wait_min_day"] = pub.groupby("day").queue_wait_h.mean() * 60
    del ev
    ep = E.berlin_episodes(run) if run.startswith("BE__") else E.episodes(run)
    ep = ep[["day", "start_h", "first_attempt_success", "connected", "waiting_time_min", "unserved"]].copy()
    ep["d"] = (ep.start_h // 24).astype(int) + 1
    g = ep.groupby("d")
    out["rconn_day"] = g.first_attempt_success.mean()
    out["episodes_day"] = g.size()
    out["unserved_day"] = g.unserved.sum()
    w = ep[(ep.start_h >= T0) & (ep.start_h < T1)]
    out["rconn_week"] = float(w.first_attempt_success.mean())
    out["wait_week"] = float(w[w.connected.astype(bool)].waiting_time_min.mean())
    out["unserved_week"] = int(w.unserved.astype(bool).sum())
    out["episodes_week"] = int(len(w))
    del ep, w
    if run.startswith("BE__"):
        st = pd.read_csv(E.BER / f"runs/{run}/stranded_events.csv", usecols=["day", "time_h"])
    else:
        st = pd.read_csv(E.MAC / f"runs/{run}/stranded_events.csv", usecols=["day", "time_h"])
    st["t"] = (st.day - 1) * 24 + st.time_h
    out["stranded_week"] = int(((st.t >= T0) & (st.t < T1)).sum())
    a = E.aggregated(run, cols=("day", "district_id", "time_bin", "uf", "ev_load_mw", "num_chargers"))
    a = a[["t", "district_id", "uf", "ev_load_mw"] + (["num_chargers"] if "num_chargers" in a else [])].copy()
    out["uf"] = a.pivot(index="t", columns="district_id", values="uf")
    out["grid_ev_mw"] = a.groupby("t").ev_load_mw.sum()
    if "num_chargers" in a:
        nc = a.pivot(index="t", columns="district_id", values="num_chargers").iloc[0]
        out["ports"] = nc
    pickle.dump(out, open(f, "wb"))
    return out


def week_slice(arr):
    """Production-week part of a half-hour series over EDGES."""
    c = 0.5 * (EDGES[:-1] + EDGES[1:])
    m = (c >= T0) & (c < T1)
    return c[m], arr[m]


def stack(series_list):
    a = np.vstack(series_list)
    return a.mean(0), a.min(0), a.max(0)


