#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import ast
import os
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
LIB = CODE / "f2lib"
sys.path.insert(0, str(LIB))
THR = {"ufi": 10.0, "rconn": 0.01, "wt": 2.0}
DUR = [3, 6, 9, 12, 15, 18, 21, 24, 36, 48, 60, 72, 96, 120]


def load_operational_data():
    tree = ast.parse((LIB / "operational_data.py").read_text())
    paths = {"P1F": str(ROOT / "data/f2/tipping_selected84.csv"), "P2F": str(ROOT / "data/f2/operational_all_runs.csv")}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in paths:
            n.value = ast.Constant(paths[n.targets[0].id])
    ast.fix_missing_locations(tree)
    mod = types.ModuleType("operational_data"); mod.__file__ = str(LIB / "operational_data.py")
    sys.modules["operational_data"] = mod
    exec(compile(tree, mod.__file__, "exec"), mod.__dict__)
    return mod


P = load_operational_data()
CF, LU = P.CF, P.LU


def values(mk):
    R = P.RUNS; S42 = R[R.seed == 42]

    def val(cs, c, d):
        if cs == "neither": return float(P.p1cell(c, d, mk))
        q = S42[(S42.control_state == cs) & (S42.cap_label == "nocap") & (S42.cfg == c) & (S42.dur == d)][mk]
        return float(q.iloc[0])
    cf = [c for c in CF for d in DUR]
    a = np.array([val("neither", c, d) for c in CF for d in DUR]); b = np.array([val("both", c, d) for c in CF for d in DUR])
    return cf, a, b


