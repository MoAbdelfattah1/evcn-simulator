"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import evcnfig as E  # noqa: E402
import R1_common as C1  # noqa: E402
import r1_data as D  # noqa: E402

OUT = "../figures_v2/R1_normal"
S = D.load()
N = D.N_EV
CASES = ["six", "ber"]
TIER = ["L0_safety", "L3_public", "L2_work", "L1_home", "L1_home_overnight"]


# ----------------------------------------------------------------- derived quantities
def wk(arr):
    return C1.week_slice(arr)


def per_ev_power(case, key="load_loc", kind=None):
    """kW per EV over the analysed week (half hour), mean, low, high over replications."""
    arrs = []
    for s in S[case]:
        d = s[key]
        a = sum(d.values()) if kind is None else d.get(kind, np.zeros_like(next(iter(d.values()))))
        arrs.append(wk(a)[1] * 1000.0 / N[case])
    t = wk(next(iter(S[case][0][key].values())))[0]
    a = np.vstack(arrs)
    return t, a.mean(0), a.min(0), a.max(0)


def uf_net(case):
    arrs = []
    for s in S[case]:
        u = s["uf"]
        u = u[(u.index >= C1.T0) & (u.index < C1.T1)]
        w = s["ports"].reindex(u.columns).astype(float)
        arrs.append((u * w).sum(1).values / w.sum())
    a = np.vstack(arrs)
    return u.index.values + 0.25, a.mean(0), a.min(0), a.max(0), a


def daily(case, what):
    """day x replication frame for the analysed week."""
    cols = {}
    for s in S[case]:
        if what == "charged_ev":
            v = s["trace_day"].charged
        elif what == "charged_mwh":
            v = s["trace_day"].charged_mwh
        elif what == "drive_ev":
            v = s["trace_day"].drive
        elif what == "public_ev":
            x = s["sessions_day_layer"].loc[3:9]
            v = (x.get("L0_safety", 0) + x.get("L3_public", 0)) / N[case]
        elif what == "sessions_ev":
            v = s["sessions_day_layer"].loc[3:9].sum(1) / N[case]
        elif what == "rconn":
            v = s["rconn_day"].loc[3:9]
        elif what == "uf_peak":
            u = s["uf"]
            w = s["ports"].reindex(u.columns).astype(float)
            net = (u * w).sum(1) / w.sum()
            v = net.groupby((net.index // 24).astype(int) + 1).max().loc[3:9]
        cols[s["run"]] = pd.Series(v).loc[3:9].values
    return pd.DataFrame(cols, index=range(3, 10))


def indicators(case):
    rows = []
    for s in S[case]:
        e = s["energy_day_layer"].loc[3:9]
        n = s["sessions_day_layer"].loc[3:9]
        rows.append({"drive": s["drive"], "charged_ev": s["charged"], "energy": e.sum(1).mean(),
                     "sessions": n.sum(1).mean(), "public": n[["L0_safety", "L3_public"]].sum(1).mean(),
                     "rconn": s["rconn_week"], "wait": s["wait_week"], "unserved": s["unserved_week"],
                     "stranded": s["stranded_week"], "requests": s["episodes_week"] / 7.0})
    d = pd.DataFrame(rows)
    _, _, _, _, ufa = uf_net(case)
    d["uf_peak"] = ufa.max(1)
    return d


def tier_per_ev(case, what="energy_day_layer"):
    rows = []
    for s in S[case]:
        x = s[what].loc[3:9].mean().reindex(D_TIERS, fill_value=0) / N[case]
        rows.append(x)
    d = pd.DataFrame(rows)
    return d.mean(), d.min(), d.max()


D_TIERS = TIER


def km(case):
    return S[case][0]["km"]  # replication s42 (the only one with distances in its trace file)


def spread(v):
    v = np.asarray(v, float)
    return f"{100 * (v.max() - v.min()) / abs(v.mean()):.1f}" if abs(v.mean()) >= 0.05 else "n/a"


def numbers():
    """Print every number quoted in OPTIONS.md."""
    for c in CASES:
        I = indicators(c)
        print(f"== {c}")
        for k in I.columns:
            v = I[k].values
            print(f"  {k:12s} mean {v.mean():12.4f} min {v.min():12.4f} max {v.max():12.4f}")
        s0 = S[c][0]
        print("  km (s42)", round(s0["km"], 2), "kWh/km", round(s0.get("kwh_per_km", np.nan), 4),
              "no drive share", round(s0["share_no_drive"], 4), "km q", {k: round(v, 1) for k, v in s0["km_q"].items()})
        for k in ["public", "home", "work"]:
            t, m, lo, hi = per_ev_power(c, kind=k)
            i = int(np.argmax(m))
            print(f"  peak {k} kW/EV {m[i]:.3f} [{lo[i]:.3f},{hi[i]:.3f}] at h {t[i]:.2f}; MW {m[i] * N[c] / 1000:.1f}")
        t, m, lo, hi = per_ev_power(c)
        print(f"  total peak kW/EV {m.max():.3f}, max band width {np.max(hi - lo):.3f}")
        t, m, lo, hi, a = uf_net(c)
        print(f"  uf peak mean {m.max():.3f}; per replication peak {a.max(1).min():.3f}..{a.max(1).max():.3f}")
        dd = daily(c, "charged_mwh")
        print("  daily MWh mean per day", dd.mean(1).round(1).to_dict(), "min", dd.values.min().round(1),
              "max", dd.values.max().round(1))
        m, lo, hi = tier_per_ev(c)
        tot = m.sum()
        print("  tier kWh/EV", (m * 1000).round(2).to_dict(), "shares", (100 * m / tot).round(1).to_dict())
        m, lo, hi = tier_per_ev(c, "sessions_day_layer")
        print("  tier sessions/100EV", (m * 100).round(1).to_dict())
        a = np.vstack([s["rconn_pool"] for s in S[c]])
        print("  pooled 60 min rconn: min of mean", np.nanmin(np.nanmean(a, 0)).round(3), "mean",
              np.nanmean(a).round(4))
        w = np.vstack([s["wt_pool"] for s in S[c]])
        print("  pooled 60 min wt: max of mean", np.nanmax(np.nanmean(w, 0)).round(2))
    print("grid side Berlin", daily("ber", "charged_mwh").values.mean() / D.ETA)
    print("straub per EV", [x / N["ber"] * 1000 for x in D.REF["straub"]])


