#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import addon74 as X  # noqa: E402

A, B, V, DUR, np, G = X.A, X.B, X.V, X.DUR, X.np, X.G
OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
R4 = [12, 24, 48, 120]
SETS = ["relay_only", "shed_only", "both"]
MT = ["ufi", "ufr", "rconn", "wt"]
A.NAMEM["ufi"] = r"Utilisation factor increase (\%)"


