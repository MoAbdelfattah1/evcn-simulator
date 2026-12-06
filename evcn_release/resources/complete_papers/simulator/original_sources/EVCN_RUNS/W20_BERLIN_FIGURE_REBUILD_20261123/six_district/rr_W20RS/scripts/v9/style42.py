"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations
import os, tempfile, json
import numpy as np
import pandas as pd
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIG, DATA = ROOT / "figures", ROOT / "data"

# ---------------------------------------------------------------- fixed visual identity (COMMON_BRIEF)
NC, EV, NS = "No controller", "EVCAR", "NSGA-II policy"
DURS = [12, 24, 48, 120]


