#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import sys


import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
from decimal import ROUND_HALF_UP, Decimal  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE.parent                                            # 71_options_v2_20261007
OPS = OUT.parent
TAB, FIG, LOG, DATA = OUT / "tab", OUT / "fig", OUT / "logs", OUT / "data"
os.environ["MPLCONFIGDIR"] = str(OUT / "mirror/.mpl")
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import build67 as G  # noqa: E402

B, B5, P3, bm, W = G.B, G.B5, G.P3, G.bm, G.W
READ = {}

DUR = list(G.DUR)                                            # 14 durations with both controls
ABLD = list(G.ABLD)                                          # 10 one control durations of folder 67
GAPD = [3, 6, 9, 36]                                         # one control gap fill (running)
CF = list(G.CF)                                              # D3, D4, D5, D6, D4+D6, D3+D4+D5
MEAS = ["ufi", "ufr", "rconn", "wt"]                         # table part order
THR = {"ufi": 10.0, "ufr": 2.0, "rconn": 0.01, "wt": 2.0}    # main thresholds (recovery 2 h, brief v3)
ND = dict(G.ND)
DASH = "--"                                                  # en dash in LaTeX
NR = "n.r."
GAP_STATUS: dict = {}


def md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def rd(path, **kw):
    path = Path(path)
    READ[str(path)] = md5(path)
    return pd.read_csv(path, **kw)


def half_up(v, nd):
    return float(Decimal(repr(float(v))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP))


# ================================================================================================ values
def load_one_control(V):
    """THE function that loads the one control values (relay tripping only, load shedding only).

    Folder 67 (G.load_values, unchanged): ablation_effects_by_configuration.csv (utilisation, reliability, waiting) and
    recovery_sustained_ablation.csv (sustained recovery, 0.5 h) at 12, 15, 18, 21, 24, 48, 60, 72, 96, 120 h.
    Gap fill: ../data/oc_gapfill_values.csv (written by refresh_gapfill.py) at 3, 6, 9 and 36 h, integrated only when
    ../data/oc_gapfill_status.json says that all 48 runs are complete. Returns V (updated) and the one control
    durations."""
    global GAP_STATUS
    durs = list(ABLD)
    f, s = DATA / "oc_gapfill_values.csv", DATA / "oc_gapfill_status.json"
    GAP_STATUS = json.loads(s.read_text()) if s.exists() else dict(runs_measured=0, complete=False)
    if f.exists() and GAP_STATUS.get("complete"):
        g = rd(f)
        assert len(g) == 48 and g[["control_state", "location_label", "duration_h"]].drop_duplicates().shape[0] == 48
        gm = rd(DATA / "oc_gapfill_measures.csv")             # the gate of gapfill_measures_71.py (config_snapshot.json)
        assert len(gm) == 48 and gm.gate_gate_ok.astype(bool).all(), "gap fill gate"
        q_ = g.merge(gm, on="case_id")
        assert len(q_) == 48
        for mk in MEAS:
            x_, y_ = q_[mk].to_numpy(float), q_[f"table_{mk}"].to_numpy(float)
            assert np.array_equal(x_, y_, equal_nan=True), ("gap fill values differ between the two files", mk)
        assert sorted(g.duration_h.unique()) == GAPD and set(g.location_label) == set(CF)
        for mode in ("relay_only", "shed_only"):
            q = g[g.control_state == mode]
            for mk in MEAS:
                ser = V[(mk, mode)].copy()
                for r in q.itertuples():
                    v = float(getattr(r, mk))
                    assert np.isfinite(v), (mode, mk, r.case_id)
                    ser[(r.location_label, int(r.duration_h))] = v
                V[(mk, mode)] = ser
        durs = sorted(set(durs) | set(GAPD))
    return V, durs


# ================================================================================================ number strings
def f(mk, v):
    """table number with the dash rule of 7 October (the author): a dash means no change, i.e. no configuration in the
    category (no change beyond the threshold) or a value that rounds to zero at the printed precision; never 0, 0.0,
    0.00 or a signed zero; recovery changes with one decimal and sign."""
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return DASH
    if half_up(v, ND[mk]) == 0:
        return DASH
    return G.fmt(mk, v)


# ================================================================================================ partial charging
PCD = [12, 15, 24, 48, 72, 120]                              # 4.2 durations (7.5 h removed on 7 October, author)


def pc_options_all(a, thr_rec):
    """the Table 4 cells (part2_43.options: value at 100% and the M-B change of each strategy) at every partial
    charging duration, from part2_43.changes on the folder 67 file (six configurations, nine strategies);
    thr_rec = the recovery threshold of the M-B rule. Per cell: v = the M-B mean at printed precision (as
    part2_43.options), raw = the M-B mean at full precision, pv = v; s = DASH where no configuration changes beyond
    the threshold or v rounds to zero (dash rule of 7 October); and the direction split of rule 3 (worse / better /
    same, the mean change of the worse and of the better configurations) at the same thresholds."""
    E, Bv = a.changes(a.NEW_CSV)
    READ[str(a.NEW_CSV)] = md5(a.NEW_CSV)
    old = dict(a.THR)
    a.THR["ufr"] = thr_rec
    durs_saved = a.DURS
    try:
        a.DURS = list(PCD)
        O = {"MB": {}, "SPLIT": {}, "base_str": {}, "base": {}}
        for mk in MEAS:
            for st in ("on", "off"):
                for du in PCD:
                    b = Bv[(mk, st, du)]
                    assert np.isfinite(b).all() and len(b) == 6, (mk, st, du)
                    O["base_str"][(mk, st, du)], O["base"][(mk, st, du)] = a.base_str(mk, b)
                    for lv in a.LEVELS:
                        e = E[(mk, st, du, lv)]
                        assert np.isfinite(e).all() and len(e) == 6, (mk, st, du, lv)
                        w, bb = a.worse(mk, e), a.better(mk, e)
                        ch = w | bb
                        O["SPLIT"][(mk, st, du, lv)] = dict(
                            nw=int(w.sum()), nb=int(bb.sum()), ns=int((~ch).sum()), n=len(e),
                            mw=float(e[w].mean()) if w.any() else None, mb=float(e[bb].mean()) if bb.any() else None)
                        if ch.any():
                            raw = float(e[ch].mean())
                            v = a.p.half_up(raw, ND[mk])
                            O["MB"][(mk, st, du, lv)] = dict(v=v, raw=raw, pv=v, s="x" if v != 0 else DASH,
                                                             nw=int(w.sum()), nb=int(bb.sum()), n=len(e))
                        else:
                            O["MB"][(mk, st, du, lv)] = dict(v=0.0, raw=None, pv=0.0, s=DASH, nw=0, nb=0, n=len(e))
    finally:
        a.THR.update(old)
        a.DURS = durs_saved
    return E, Bv, O


# ================================================================================================ figures 4.2
PCA = None                                                   # part2_43 (mirror), set in main
DLAB = {12: "12", 15: "15", 24: "24", 48: "48", 72: "72", 120: "120"}


