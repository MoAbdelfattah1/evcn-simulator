#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final77 as F7  # noqa: E402  (applies the % units and the values only labels)

F = F7.F
X, A, B, V, DUR, np = F.X, F.A, F.B, F.V, F.DUR, F.np
OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
R4 = [12, 24, 48, 120]
SETS = ["relay_only", "shed_only", "both"]
ORDER = ["ufi", "rconn", "wt", "ufr"]                      # order, recovery added as the fourth part
PART = {"ufi": r"\textbf{Utilisation factor increase (\%)}", "rconn": r"$\Delta$ \textbf{Connection reliability drop}",
        "wt": r"$\Delta$ \textbf{Waiting time rise (min)}", "ufr": r"\textbf{Recovery time (h)}"}


