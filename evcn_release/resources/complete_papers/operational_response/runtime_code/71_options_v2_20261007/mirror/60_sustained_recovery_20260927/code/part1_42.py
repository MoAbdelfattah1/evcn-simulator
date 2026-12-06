#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE / "w42"))
import build_options_W_P4 as W  # noqa: E402

bm = W.bm
CF, DUR, SAME_H = bm.CF, bm.DUR, bm.SAME_H


