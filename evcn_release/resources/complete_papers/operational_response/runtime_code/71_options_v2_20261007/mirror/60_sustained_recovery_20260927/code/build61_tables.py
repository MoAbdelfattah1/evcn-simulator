#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE))
import part2_43 as a  # noqa: E402

p, bt, bt7 = a.p, a.bt, a.bt7
MEAS, SETS, DURS, REV = a.MEAS, a.SETS, a.DURS, a.REV


# ================================================================================================ Table 2 (M-C form)
DUR = [3, 6, 9, 12, 15, 18, 21, 24, 36, 48, 60, 72, 96, 120]


