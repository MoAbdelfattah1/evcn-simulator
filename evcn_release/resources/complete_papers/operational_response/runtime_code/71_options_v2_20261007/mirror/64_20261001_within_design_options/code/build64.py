#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations
import re, sys, shutil, json
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
P2 = ROOT.parent
F60 = P2 / "60_sustained_recovery_20260927"
sys.path.insert(0, str(F60 / "code"))
import part3_41 as P3                     # noqa: E402  (Table 2 values, Figure 2 panel code, style)
import part1_42 as P1                     # noqa: E402  (Table 3 / Figure 3 builders via w42)
W, bm = P1.W, P1.bm
DUR = P3.DUR


# ================================================================================================ values
def values(mk):
    """(cf, dur, OFF, ON) for the 84 cases in CF x DUR order; recovery from the sustained file at 0.5 h."""
    if mk == "ufr":
        m = pd.read_csv(F60 / "data/matched_control_effects_sustained.csv")
        m = m[m.metric == "recovery"].set_index(["location_label", "duration_h"])
        cf = [c for c in P3.CF for d in DUR]
        a = np.array([bm.r05(m.loc[(c, d), "matched_no_control_outcome"]) for c in P3.CF for d in DUR])
        b = np.array([bm.r05(m.loc[(c, d), "control_outcome"]) for c in P3.CF for d in DUR])
    else:
        cf, a, b = P3.values(mk)
        a, b = np.asarray(a, float), np.asarray(b, float)
    dd = np.array([d for c in P3.CF for d in DUR])
    return cf, dd, a, b


THR = {"ufi": 10.0, "rconn": 0.01, "wt": 2.0, "ufr": 3.0}
ND = {"ufi": 0, "rconn": 2, "wt": 0, "ufr": 1}
PART = {"ufi": r"\textbf{Utilisation factor increase (\%)}", "rconn": r"$\Delta$ \textbf{Connection reliability drop}",
        "wt": r"$\Delta$ \textbf{Waiting time rise (min)}", "ufr": r"\textbf{Recovery time (h)}"}


