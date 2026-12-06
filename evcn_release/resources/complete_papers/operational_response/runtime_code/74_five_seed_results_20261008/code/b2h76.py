#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
sys.path.insert(0, str(OUT.parent / "72_seed_options_20261008/code"))
import exhibits72 as E72  # noqa: E402

S, B, X, F0, np, pd = E72.S, E72.B, E72.X, E72.F0, E72.np, E72.pd

FIG, TAB = OUT / "fig", OUT / "tab"
FIG.mkdir(exist_ok=True); TAB.mkdir(exist_ok=True)
ORDER, SETS, R7, R4, DUR, SEEDS = S.ORDER, S.SETS, S.R7, S.R4, S.DUR, S.SEEDS
THR, ND, DASH = S.THR, S.ND, B.DASH
A_PC = S.A_PC
REV = A_PC.REV


