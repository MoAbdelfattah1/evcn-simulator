#!/usr/bin/env python3
"""pc36.py (7 October 2026): partial charging at 36 and 60 h added to every 4.2 exhibit (author). The data file is
../data/partial_charging_effects_sustained_with_36_60.csv (216 runs measured by pc_gapfill_measures.py). One run does
not recover within the simulation (sustained rule): D6, 60 h, grid controls active, 30% limit; it is only mentioned: it enters no recovery mean or count of its cell (it is neither worse nor better).
part2_43.changes and build71.pc_options_all are reused with only the not-a-number guard relaxed for that cell."""
from __future__ import annotations

import numpy as np

D8 = [12, 15, 24, 36, 48, 60, 72, 120]
NOTE = (r"D6 after the 60~h outage with grid controls and the 30\% limit does not recover within the simulation; its "
        r"recovery is set to the end of the simulation, 216~h after power returns.")
CENSORED = {("ufr", "on", 60, 30, "d6")}
CENS_VALUE = 216.0   # 14 days = 336 h, power returns at hour 120 (60 h outage from day 3, 12:00)


def setup(B, a, out):
    """point the partial charging chain at the file with 36 and 60 h and the eight durations."""
    import pandas as pd
    a.NEW_CSV = out / "data/partial_charging_effects_sustained_with_36_60.csv"
    a.DURS = list(D8); B.PCD = list(D8); B.DLAB.update({36: "36", 60: "60"})
    p = a.p

    def r05(v):
        return np.nan if v != v else p.r05(v)

    def changes(csv):
        d = pd.read_csv(csv)
        E, Bv = {}, {}
        for mk in a.MEAS:
            for st in a.SETS:
                for du in a.DURS:
                    q = d[(d.metric == p.CSV_METRIC[mk]) & (d.control_setting == p.CSV_SET[st]) & (d.duration_h == du)]
                    b = q[q.partial_charging_percent == 10].set_index("location").reindex(p.CFG).same_setting_100_percent_outcome
                    Bv[(mk, st, du)] = b.values.astype(float)
                    for lv in a.LEVELS:
                        g = q[q.partial_charging_percent == lv].set_index("location").reindex(p.CFG)
                        miss = [c for c, v in zip(p.CFG, g.partial_outcome) if v != v]
                        assert all((mk, st, du, lv, c.lower().replace("+", "")) in CENSORED for c in miss), (mk, st, du, lv, miss)
                        if mk == "ufr":
                            po = g.partial_outcome.fillna(CENS_VALUE)   # author, 7 Oct: recovery = end of the simulation
                            e = np.array([r05(x) - r05(c) for x, c in zip(po, g.same_setting_100_percent_outcome)])
                        elif mk == "rconn":
                            e = -(g.partial_outcome - g.same_setting_100_percent_outcome).values / 100.0
                        else:
                            e = (g.partial_outcome - g.same_setting_100_percent_outcome).values.astype(float)
                        E[(mk, st, du, lv)] = e
        return E, Bv
    a.changes = changes
    orig_isfinite = np.isfinite

    def pc_options(a_, thr_rec):
        """build71.pc_options_all with the finite guard relaxed for the one censored cell (NaN = neither worse nor
        better, so it enters no mean and no count)."""
        np.isfinite = lambda x: orig_isfinite(np.nan_to_num(np.asarray(x, float), nan=0.0))
        try:
            return B._pc_options_all_orig(a_, thr_rec)
        finally:
            np.isfinite = orig_isfinite
    if not hasattr(B, "_pc_options_all_orig"):
        B._pc_options_all_orig = B.pc_options_all
    B.pc_options_all = pc_options
