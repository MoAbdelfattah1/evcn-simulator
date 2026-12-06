#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

from pathlib import Path

import d56 as p

MEAS, LEVELS, DURS, SETS, ND = p.MEAS, p.LEVELS, p.DURS, p.SETS, p.ND
PART = {"ufi": r"Utilisation factor increase (\%) and its change from no partial charging (points)",
        "ufr": r"Recovery time and its change from no partial charging (h)",
        "rconn": r"Connection reliability drop and its change from no partial charging",
        "wt": r"Waiting time rise and its change from no partial charging (min)"}
DASH = "--"


