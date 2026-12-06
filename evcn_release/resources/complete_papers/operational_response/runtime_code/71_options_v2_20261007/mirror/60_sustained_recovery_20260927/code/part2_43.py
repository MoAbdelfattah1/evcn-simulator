#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
sys.path.insert(0, str(CODE / "v57"))
import d56 as p  # noqa: E402
import build_tables as bt  # noqa: E402
import build_tables57 as bt7  # noqa: E402

MEAS, LEVELS, DURS, SETS, ND = p.MEAS, p.LEVELS, p.DURS, p.SETS, p.ND
REV = LEVELS[::-1]
THR = {"ufi": 10.0, "ufr": 3.0, "rconn": 0.01, "wt": 2.0}
NEW_CSV = ROOT / "data/partial_charging_effects_sustained.csv"


def base_str(mk, b):
    if mk == "ufr":                                     # printed as TT6 / Table 3 print it (Python format rounding)
        v = float(f"{np.mean([p.r05(x) for x in b]):.1f}")
        return f"{v:.1f}", v
    if mk == "rconn":
        v = p.half_up(float(-np.mean(b) / 100.0), 2)
    else:
        v = p.half_up(float(np.mean(b)), ND[mk])
    return p.fmt_tex(mk, v), v


def worse(mk, e):
    return e < -THR[mk] - 1e-9 if mk == "rconn" else e > THR[mk] + 1e-9


def better(mk, e):
    return e > THR[mk] + 1e-9 if mk == "rconn" else e < -THR[mk] - 1e-9


# ============================================================================================ tables (TT6 layout)
PART = bt7.PART


