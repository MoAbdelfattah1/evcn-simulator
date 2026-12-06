#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

from pathlib import Path

import d56 as p

MEAS, LEVELS, DURS, SETS = p.MEAS, p.LEVELS, p.DURS, p.SETS
REV = LEVELS[::-1]                                   # 90% ... 10%
PART = {"ufi": r"Utilisation factor increase (\%)", "ufr": r"Recovery time (h)",
        "rconn": r"Connection reliability drop", "wt": r"Waiting time rise (min)"}


