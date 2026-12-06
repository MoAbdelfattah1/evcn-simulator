#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations
import re, sys, shutil, json
from pathlib import Path
import numpy as np, pandas as pd
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
P2 = ROOT.parent
sys.path.insert(0, str(P2 / "64_20261001_within_design_options/code"))
import build64 as B
W, bm, P1 = B.W, B.bm, B.P1
DUR = B.DUR
EV = pd.read_csv("<original_project_folder>/LATEST_PAPERS_JUNE_JULY_2026/03_Operational_Response/67_new_corpus_results_20261006/data/events_both_seed42_newcorpus.csv")
_g = EV.groupby("dur")
bm.TS = [int(f"{100 * q.trips_after.sum() / q.trips.sum():.0f}") for _, q in _g]
bm.SS = [int(f"{100 * q.sheds_after.sum() / q.sheds.sum():.0f}") for _, q in _g]  # 67


LAB = {"d3": "D3", "d4": "D4", "d5": "D5", "d6": "D6", "d4d6": "D4+D6", "d3d4d5": "D3+D4+D5"}


