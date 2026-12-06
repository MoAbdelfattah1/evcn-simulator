"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCR = HERE.parent
sys.path[:0] = [str(SCR), str(SCR / "v2"), str(SCR / "v3"), str(SCR / "v4"), str(SCR / "v5"), str(HERE)]

ROOT = SCR.parent
FIG = ROOT / "figures_v5_1"
FIG.mkdir(exist_ok=True)
CACHE = ROOT / "data/cache/v5_1"
CACHE.mkdir(parents=True, exist_ok=True)
VIEW_E1 = ROOT / "data/berlin_partE1_view"
SEEDS10 = [42, 100042, 200042, 300042, 400042, 500042, 600042, 700042, 800042, 900042]
RESP = ["none", "het", "uniform"]


