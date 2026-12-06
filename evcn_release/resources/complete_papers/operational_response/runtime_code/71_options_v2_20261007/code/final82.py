#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final81 as F1  # noqa: E402

F0, F9, F = F1.F0, F1.F9, F1.F
X, A, B, V, DUR, np = F.X, F.A, F.B, F.V, F.DUR, F.np

OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
ORDER, R7 = F0.ORDER, F0.R7


