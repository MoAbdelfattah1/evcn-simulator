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


