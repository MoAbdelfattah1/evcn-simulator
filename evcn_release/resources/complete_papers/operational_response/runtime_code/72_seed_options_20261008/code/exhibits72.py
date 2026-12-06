#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import seeds72 as S  # noqa: E402

np, pd, B, X, F0 = S.np, S.pd, S.B, S.X, S.F0
F2 = S.F3.F2                                               # final82: legend handlers of Figure 2

OUT = S.OUT
FIG, TAB = OUT / "fig", OUT / "tab"
FIG.mkdir(exist_ok=True); TAB.mkdir(exist_ok=True)
ORDER, SETS, R7, R4, DUR, SEEDS, NEW = S.ORDER, S.SETS, S.R7, S.R4, S.DUR, S.SEEDS, S.NEW
THR, ND, DASH = S.THR, S.ND, B.DASH
PART = F0.PART
A_PC = S.A_PC


def bstr(mk, v):
    return X.T.base_s(mk, v)


# ================================================================================================ Table 2 options
REV = A_PC.REV


