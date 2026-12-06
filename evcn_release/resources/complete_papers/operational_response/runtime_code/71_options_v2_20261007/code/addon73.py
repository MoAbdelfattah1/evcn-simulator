#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import addon72 as A  # noqa: E402

B, V, OCD, DUR = A.B, A.V, A.OCD, A.DUR
np, G = B.np, B.G
OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
SETS = ["relay_only", "shed_only", "both"]


def base_s(mk, v):
    return f"{v:.1f}" if mk == "ufr" else G.fmt(mk, v)


