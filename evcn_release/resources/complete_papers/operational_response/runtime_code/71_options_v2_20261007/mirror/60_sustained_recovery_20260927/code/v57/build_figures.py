#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE / "lib"))

import numpy as np  # noqa: E402

import d56 as p  # noqa: E402


MEAS, LEVELS, DURS, SETS, ND = p.MEAS, p.LEVELS, p.DURS, p.SETS, p.ND


