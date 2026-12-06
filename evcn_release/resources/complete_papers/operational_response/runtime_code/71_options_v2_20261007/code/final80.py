#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final79 as F9  # noqa: E402

F8, F = F9.F8, F9.F
X, A, B, V, DUR, np = F.X, F.A, F.B, F.V, F.DUR, F.np

OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
R7 = [3, 12, 15, 24, 36, 48, 120]
R4 = [12, 24, 48, 120]
SETS, ORDER, PART = F8.SETS, F8.ORDER, F8.PART
THR = {"ufi": 10.0, "ufr": 2.0, "rconn": 0.01, "wt": 2.0}


