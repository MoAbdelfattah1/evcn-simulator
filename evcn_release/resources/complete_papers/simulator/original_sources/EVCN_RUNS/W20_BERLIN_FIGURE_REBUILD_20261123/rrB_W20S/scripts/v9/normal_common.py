"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCR = HERE.parent
sys.path[:0] = [str(SCR), str(SCR / "v2"), str(SCR / "v5"), str(SCR / "v5_1"), str(HERE)]

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

# ---- R1 summaries with all 10 Berlin replications (as scripts/v5_1/berlin_normal10.py, without copying caches)
import v51_common as W  # noqa: E402
import evcnfig as E  # noqa: E402
E.CACHE = W.CACHE
E.BER = W.VIEW_E1
import dash  # noqa: E402
dash.BER = W.VIEW_E1
dash.CACHE = W.CACHE / "dash"
import r1_data as D  # noqa: E402
D.BER = [f"BE__normal__s{s}" for s in W.SEEDS10]
for _r in D.SIX + D.BER:
    assert (W.CACHE / f"v2_r1_{_r}.pkl").exists(), _r          # read only: never build a summary here
import r1_figures as R1  # noqa: E402
assert len(R1.S["ber"]) == 10 and len(R1.S["six"]) == 10

import style42 as S  # noqa: E402

import normal_data as ND  # noqa: E402
DATA = ND.build()
OUT = ND.OUT


# ---------------------------------------------------------------- numbers
def six_district_table():
    """per district (1..6) and 'all': mean over 10 replications (min, max in *_lo/_hi)."""
    six = DATA["six"]
    rows = {}
    ports = six[0]["ports"]
    def stat(vals):
        v = np.asarray(vals, float)
        return v.mean(), v.min(), v.max()
    for d in range(1, 7):
        r = {}
        r["uf_wd"] = stat([s["uf_wd"][d] for s in six])
        r["uf_pk"] = stat([s["uf_pk"][d] for s in six])
        r["spp"] = stat([s["d_sessions"].sess[d] / ports[d] / 7 for s in six])
        r["sess_day"] = stat([s["d_sessions"].sess[d] / 7 for s in six])
        r["mwh_day"] = stat([s["d_sessions"].mwh[d] / 7 for s in six])
        r["rconn"] = stat([s["rq"].ok[d] / s["rq"].req[d] for s in six])
        r["wait"] = stat([s["wt"]["sum"][d] / s["wt"]["size"][d] for s in six])
        r["req_day"] = stat([s["rq"].req[d] / 7 for s in six])
        r["ports"] = (ports[d],) * 3
        rows[d] = r
    a = {}
    a["uf_wd"] = stat([s["net_wd"] for s in six])
    a["uf_pk"] = stat([s["net_pk"] for s in six])
    a["spp"] = stat([s["d_sessions"].sess.sum() / ports.sum() / 7 for s in six])
    a["sess_day"] = stat([s["d_sessions"].sess.sum() / 7 for s in six])
    a["mwh_day"] = stat([s["d_sessions"].mwh.sum() / 7 for s in six])
    a["rconn"] = stat([s["city"]["ok"] / s["city"]["req"] for s in six])
    a["wait"] = stat([s["city"]["wt_mean"] for s in six])
    a["req_day"] = stat([s["city"]["req"] / 7 for s in six])
    a["ports"] = (ports.sum(),) * 3
    rows["all"] = a
    return rows


def tang_shapes():
    tg = DATA["tang"]
    C = np.vstack([(s["prof"]["all"].total_load_mw / s["prof"]["all"].total_load_mw.mean()).values for s in DATA["six"]])
    h = np.arange(C.shape[1]) * 0.5
    m = C.mean(0)
    r = float(np.corrcoef(m[:len(tg)], tg.norm.values)[0, 1])
    rr = [float(np.corrcoef(c[:len(tg)], tg.norm.values)[0, 1]) for c in C]
    mad = float(np.mean(np.abs(m[:len(tg)] - tg.norm.values)))
    return dict(h=h, mean=m, lo=C.min(0), hi=C.max(0), C=C, tang=tg, r=r, r_lo=min(rr), r_hi=max(rr), mad=mad,
                peak_h=float(h[m.argmax()]), peak=float(m.max()), trough_h=float(h[m.argmin()]), trough=float(m.min()),
                t_peak_h=float(tg.h[tg.norm.idxmax()]), t_peak=float(tg.norm.max()),
                t_trough_h=float(tg.h[tg.norm.idxmin()]), t_trough=float(tg.norm.min()))


def berlin_uf_area():
    u = pd.concat([s["uf_wd"] for s in DATA["ber"]], axis=1)
    return u.mean(1), u.min(1), u.max(1)


def berlin_energy():
    """present day (dev44, 10 replications): per day x replication; 2030 (dev38, one run) per day."""
    d = R1.daily("ber", "charged_mwh")
    loc = []
    for s in R1.S["ber"]:
        e = s["energy_day_layer"].loc[3:9]
        loc.append(pd.DataFrame({"home": e.get("L1_home", 0) + e.get("L1_home_overnight", 0),
                                 "work": e.get("L2_work", 0),
                                 "public": e.get("L0_safety", 0) + e.get("L3_public", 0)}))
    locm = sum(loc) / len(loc)
    t = DATA["dev38"]
    f30 = t[t.run == "Berlin 2030 normal"].set_index("day")
    f30 = pd.DataFrame({"home": f30.energy_home_MWh, "work": f30.energy_work_MWh, "public": f30.energy_public_MWh})
    ftd = t[t.run == "Berlin today normal"].set_index("day").total
    return dict(today=d, today_loc=locm, y2030=f30, dev38_today=ftd)


