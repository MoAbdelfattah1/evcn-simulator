#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build71 as B  # noqa: E402

np, G = B.np, B.G

OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
V = G.load_values()
V, OCD = B.load_one_control(V)
DUR, CF, MEAS = B.DUR, B.CF, B.MEAS
SETS = ["relay_only", "shed_only", "both"]
NAMEM = {"ufi": "Utilisation factor increase (percentage points)", "ufr": "Recovery time (h)",
         "rconn": "Connection reliability drop", "wt": "Waiting time rise (min)"}


