#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OPT = HERE.parent                                   # 71_options_v2_20261007 (71: was 67_.../options)
OPS = OPT.parent                                    # 03_Operational_Response
F67 = OPS / "67_new_corpus_results_20261006"        # 71: data stay in folder 67 (read only)
MIR = OPT / "mirror"
sys.path.insert(0, str(MIR / "64_20261001_within_design_options/code"))
sys.path.insert(0, str(MIR / "65_20261001_evidence_vs_findings/code"))
import numpy as np                                   # noqa: E402
import pandas as pd                                  # noqa: E402
import build64 as B                                  # noqa: E402  (Table 2/3 and Figure 2/3 builders, new data)
import build65 as B5                                 # noqa: E402  (Figure 2 with recovery, Figure 3 panel (d), events)

W, bm, P1 = B.W, B.bm, B.P1
P3 = B.P3
DUR = B.DUR
ABLD = [12, 15, 18, 21, 24, 48, 60, 72, 96, 120]                 # one control durations (figures)
PCF = [12, 15, 24, 48, 72, 120]                                  # partial charging figure columns
CF = bm.CF
EV = B5.EV
M4 = ["ufi", "rconn", "wt", "ufr"]                               # figure panel order (as built)
THR = B.THR
ND = B.ND
MINUS = "$-$"
DATA = F67 / "data"
SEEDS = [42, 43, 44, 45, 46]
READ = {}                                                        # every file read -> md5 (build log)


def rd(path, **kw):
    path = Path(path)
    READ[str(path)] = hashlib.md5(path.read_bytes()).hexdigest()
    return pd.read_csv(path, **kw)


# ================================================================================================ number format
def half_up(v, nd):
    return bm.half_up(float(v), nd)


def fmt(mk, v, signed=True):
    """table number format with the TeX minus: utilisation '+1,366', reliability '-0.07', waiting '+36', recovery '51.8'."""
    nd = ND[mk]
    r = half_up(v, nd)
    if r == 0:
        return f"{0:.{nd}f}"
    s = f"{abs(r):,.{nd}f}"
    if not signed:
        return (MINUS if r < 0 else "") + s
    return ("+" if r > 0 else MINUS) + s


# ================================================================================================ values per setting
CM = {"ufi": "utilisation", "rconn": "reliability", "wt": "waiting", "ufr": "recovery"}


def load_values():
    """V[(mk, st)] = DataFrame index (cfg, dur) -> value in display units; st in base, relay_only, shed_only, both.
    base and both: build64.values (full precision the tipping point study baseline, seed 42 runs; recovery from the sustained file at
    0.5 h), exactly what the Table 2 builder reads. relay_only, shed_only: the one control file of the pipeline
    (utilisation, reliability, waiting) and its sustained recovery file (rec_sus), as build66.ablation_values reads them."""
    V = {}
    for mk in M4:
        cf, dd, a, b = B.values(mk)
        V[(mk, "base")] = pd.Series(a, index=pd.MultiIndex.from_arrays([cf, dd]))
        V[(mk, "both")] = pd.Series(b, index=pd.MultiIndex.from_arrays([cf, dd]))
    abl = rd(MIR / "REVIEW_20260925_COMMENTS/OPTION_A_RESULTS_PROTOTYPES_20260925/ablation_effects_by_configuration.csv")
    assert hashlib.md5((MIR / "REVIEW_20260925_COMMENTS/OPTION_A_RESULTS_PROTOTYPES_20260925/"
                         "ablation_effects_by_configuration.csv").read_bytes()).hexdigest() == \
        hashlib.md5((DATA / "ablation_effects_by_configuration.csv").read_bytes()).hexdigest()
    rec = rd(MIR / "63_20261001_interpretation_options/data/recovery_sustained_ablation.csv")
    rec["cfg"] = rec.location.map(B5.LAB)
    for mode in ("relay_only", "shed_only"):
        for mk in M4:
            vals = {}
            for c in CF:
                for d in ABLD:
                    if mk == "ufr":
                        r = rec[(rec.control_state == mode) & (rec.cfg == c) & (rec.duration_h == d)]
                        assert len(r) == 1
                        vals[(c, d)] = float(bm.r05(r.rec_sus.iloc[0]))
                    else:
                        r = abl[(abl.metric == CM[mk]) & (abl.control_mode == mode) & (abl.location_label == c) & (abl.duration_h == d)]
                        assert len(r) == 1
                        v = float(r.control_outcome.iloc[0])
                        vals[(c, d)] = -v / 100.0 if mk == "rconn" else v
            V[(mk, mode)] = pd.Series(vals)
    # checks: the 'both' rows of the one control file equal the seed 42 runs that build64 reads; the recovery baseline of
    # the one control file equals the sustained file's
    for mk in ("ufi", "rconn", "wt"):
        q = abl[(abl.metric == CM[mk]) & (abl.control_mode == "both")]
        for _, r in q.iterrows():
            v = -r.control_outcome / 100 if mk == "rconn" else r.control_outcome
            assert abs(v - V[(mk, "both")][(r.location_label, r.duration_h)]) < 1e-9
    q = abl[(abl.metric == "recovery") & (abl.control_mode == "relay_only")]
    for _, r in q.iterrows():
        assert float(bm.r05(r.matched_no_control_outcome)) == V[("ufr", "base")][(r.location_label, r.duration_h)]
    return V


# ================================================================================================ partial charging
def pc_modules():
    import part2_43 as a                                  # noqa: E402  (mirror 60 code: data = new sustained file)
    import build61_tables as b61                          # noqa: E402
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None) or ""
        if f.startswith(str(MIR)) and isinstance(getattr(mod, "DURS", None), list) and mod.DURS == [12, 24, 48, 120]:
            mod.DURS = list(PCF)
    return a, b61


