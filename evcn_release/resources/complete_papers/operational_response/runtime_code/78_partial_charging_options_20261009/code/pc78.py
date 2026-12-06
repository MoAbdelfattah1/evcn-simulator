#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
OPS = OUT.parent
sys.path.insert(0, str(OPS / "74_five_seed_results_20261008/code"))
sys.argv = [sys.argv[0], "v4"]
import b2h76 as M  # noqa: E402

S, B, E72, np = M.S, M.B, M.E72, M.np
R4, REV, SEEDS, DASH, ND = M.R4, M.REV, M.SEEDS, M.DASH, M.ND


