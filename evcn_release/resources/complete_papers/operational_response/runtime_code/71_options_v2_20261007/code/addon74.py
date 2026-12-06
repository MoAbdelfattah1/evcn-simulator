#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import copy
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import addon73 as T  # noqa: E402

A, B, V, OCD, DUR = T.A, T.B, T.V, T.OCD, T.DUR
np, G = B.np, B.G

OUT, TAB, FIG = B.OUT, B.TAB, B.FIG
SETS = ["relay_only", "shed_only", "both"]


