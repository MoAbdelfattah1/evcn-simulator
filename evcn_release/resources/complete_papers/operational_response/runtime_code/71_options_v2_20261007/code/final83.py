#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final82 as F2  # noqa: E402

F1, F0, F9, F = F2.F1, F2.F0, F2.F9, F2.F
B = F.B
OUT, TAB, FIG = B.OUT, B.TAB, B.FIG


