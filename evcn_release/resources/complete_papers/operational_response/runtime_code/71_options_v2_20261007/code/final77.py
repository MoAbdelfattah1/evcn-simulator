#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final76 as F  # noqa: E402

X, A, B, V, DUR, np = F.X, F.A, F.B, F.V, F.DUR, F.np
OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
SETS, MT = F.SETS, F.MT


