#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import os, sys, tempfile

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
LIB, DATA, FIG, TAB = CODE / "lib", CODE / "data", ROOT / "fig", ROOT / "tab"
sys.path.insert(0, str(LIB))

import numpy as np, pandas as pd                       # noqa: E402

CF = ["D3", "D4", "D5", "D6", "D4+D6", "D3+D4+D5"]
LU = {"D3": "I", "D4": "R", "D5": "C", "D6": "R", "D4+D6": "R+R", "D3+D4+D5": "I+R+C"}
DUR = [3, 6, 9, 12, 15, 18, 21, 24, 36, 48, 60, 72, 96, 120]
SAME_H = 3.0                                            # internal rule, never printed

TS = [71, 68, 85, 65, 35, 45, 41, 46, 13, 25, 0, 23, 15, 13]
SS = [83, 56, 69, 63, 29, 42, 49, 40, 7, 17, 0, 16, 14, 7]

X = np.arange(len(DUR), dtype=float)


# ================================================================ data
def r05(x):
    return np.round(np.asarray(x, float) * 2) / 2


def half_up(v, nd=1):
    q = Decimal(1).scaleb(-nd)
    return float(Decimal(repr(float(v))).quantize(q, rounding=ROUND_HALF_UP))


