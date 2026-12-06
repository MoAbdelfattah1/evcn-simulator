#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import re, sys

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
FIG, TAB, DATA = ROOT / "fig", ROOT / "tab", CODE / "data"
sys.path.insert(0, str(CODE))

import build_options_M_reused_copy as bm              # noqa: E402  (lib path)
import numpy as np, pandas as pd                       # noqa: E402

DUR, X, SAME_H = bm.DUR, bm.X, bm.SAME_H


