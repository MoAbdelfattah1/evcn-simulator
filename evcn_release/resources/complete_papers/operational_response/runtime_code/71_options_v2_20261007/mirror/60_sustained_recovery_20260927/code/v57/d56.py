#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np
import pandas as pd

CODE = Path(__file__).resolve().parent
CSV = CODE / "data/partial_charging_effects_by_configuration.csv"

MEAS = ["ufi", "ufr", "rconn", "wt"]
CSV_METRIC = {"ufi": "utilisation", "ufr": "recovery", "rconn": "reliability", "wt": "waiting"}
ND = {"ufi": 0, "ufr": 1, "rconn": 2, "wt": 0}
LEVELS = [10, 20, 30, 40, 50, 60, 70, 80, 90]
DURS = [12, 24, 48, 120]
SETS = ["on", "off"]
CSV_SET = {"on": "both", "off": "neither"}
CFG = ["d3", "d4", "d5", "d6", "d4d6", "d3d4d5"]
MINUS_TEX = "$-$"


def half_up(v: float, nd: int) -> float:
    q = Decimal(1).scaleb(-nd)
    r = float(Decimal(repr(float(v))).quantize(q, rounding=ROUND_HALF_UP))
    return 0.0 if r == 0 else r


def r05(v: float) -> float:
    return float((Decimal(repr(float(v))) * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP)) / 2


def fmt_tex(mk: str, v: float, plus=True) -> str:
    """'+613', '$-$45', '0.00' (the T1 format)."""
    nd = ND[mk]
    v = round(v, nd)
    if v == 0:
        return f"{0:.{nd}f}"
    return ("+" if v > 0 else MINUS_TEX) + f"{abs(v):,.{nd}f}"


