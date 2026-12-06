"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from pathlib import Path
import decimal
import json
import subprocess
import sys

import numpy as np


import seeds72 as S


def rounded(x, n):
    q = decimal.Decimal(str(float(x))).quantize(decimal.Decimal(10) ** -n, rounding=decimal.ROUND_HALF_UP)
    return float(q)

def fmt(x, n, signed=False):
    x = rounded(x, n)
    mag = f'{abs(x):,.{n}f}'
    return ('$-$' if x < 0 else '+' if signed and x > 0 else '') + mag


