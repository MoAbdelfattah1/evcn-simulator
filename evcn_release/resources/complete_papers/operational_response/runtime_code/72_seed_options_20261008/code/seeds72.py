#!/usr/bin/env python3
"""seeds72.py (8 October 2026): the five seed data layer for the seed options of Table 1, Table 2 and Figures 1 to 4.

Seed 42: the values of the version sent to the reviewer (71/code/final83 chain, read only): V of build71 for the grid
control settings (baseline = the tipping point study runs without grid control) and the partial charging changes E of
build71.pc_options_all after pc36.setup, exactly as final80.main builds them.
Seeds 100042, 200042, 300042, 400042: ../data/seed_runs_measures.csv (seed_measure.py, the same measuring chain), in the
units of build67.load_values; baseline = the run without grid control of the SAME seed; partial charging changes against
the 100% run of the same seed and setting.
Recovery that is right censored (no sustained recovery within the simulation) is set to the end of the simulation after
power returns (author, 7 October): horizon * 24 - 60 - duration hours (outage from day 3, 12:00).
Cell rules (asserted to reproduce every printed seed 42 cell): Table 1 = final80.val (mean of the configurations whose
change exceeds the threshold, None when none does or when the rounded mean is not larger than the threshold); Table 2 =
build71.pc_options_all with the threshold dash of final80.main."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
OPS = OUT.parent
sys.path.insert(0, str(OPS / "71_options_v2_20261007/code"))
sys.dont_write_bytecode = True
import final83 as F3  # noqa: E402

F0, F, B, X = F3.F0, F3.F, F3.F.B, F3.F.X
np, pd = B.np, B.pd if hasattr(B, "pd") else __import__("pandas")
V42, DUR = F.V, list(F.DUR)
THR, ND, CF = dict(F0.THR), B.ND, list(B.CF)
R7, R4 = list(F0.R7), list(F0.R4)
ORDER, SETS = list(F0.ORDER), ["relay_only", "shed_only", "both"]
SEEDS = [42, 100042, 200042, 300042, 400042]
NEW = SEEDS[1:]
SLAB = {42: "42", 100042: "100042", 200042: "200042", 300042: "300042", 400042: "400042"}
LOC = {"d3": "D3", "d4": "D4", "d5": "D5", "d6": "D6", "d4d6": "D4+D6", "d3d4d5": "D3+D4+D5"}
STMAP = {"none": "base", "both": "both", "relay_only": "relay_only", "shed_only": "shed_only"}
PST = {"both": "on", "none": "off"}
LEVELS = list(range(10, 100, 10))
CENSORED = []                                             # (case_id, value used)


# ================================================================================================ partial charging, seed 42
def _pc42():
    a, _ = F.G.pc_modules()
    B.PCA = a
    import pc36
    pc36.setup(B, a, F0.OUT)
    a.DURS = list(R4); B.PCD = list(R4)
    E, Bv, O = B.pc_options_all(a, 2.0)
    for k, c in O["MB"].items():                          # final80.main: changes no larger than the threshold -> dash
        if c["s"] != B.DASH and abs(c["v"]) <= THR[k[0]] + 1e-12:
            c.update(s=B.DASH, pv=0.0)
    return a, E, Bv, O


A_PC, E42, BV42, O42 = _pc42()
assert [{"d3": "D3", "d4": "D4", "d5": "D5", "d6": "D6", "d4d6": "D4+D6", "d3d4d5": "D3+D4+D5"}[c]
        for c in A_PC.p.CFG] == CF, (A_PC.p.CFG, CF)


# ================================================================================================ new seeds
def _ufr(r):
    if r.ufr == r.ufr:
        return float(r.ufr)
    v = float(r.sim_days) * 24.0 - 60.0 - float(r.duration_h)
    CENSORED.append((r.case_id, v))
    return v


def load_new():
    m = pd.read_csv(OUT / "data/seed_runs_measures.csv")
    assert m.gate_ok.all() and m.error.fillna("").eq("").all()
    m = m[m.outage_enabled.astype(bool)].copy()
    m["ufr_v"] = [_ufr(r) for r in m.itertuples()]
    Vs, Es, Bs = {}, {}, {}
    for s in NEW:
        q = m[m.seed == s]
        g = q[q.cap == 100]
        V = {}
        for mk, col in (("ufi", "ufi"), ("ufr", "ufr_v"), ("rconn", "rconn"), ("wt", "wt")):
            for cm, st in STMAP.items():
                x = g[g.control_mode == cm]
                V[(mk, st)] = pd.Series({(LOC[r.location], int(r.duration_h)): float(getattr(r, col)) for r in x.itertuples()})
        Vs[s] = V
        E, Bv = {}, {}
        for cm, pst in PST.items():
            ref = g[g.control_mode == cm].set_index(["location", "duration_h"])
            p = q[(q.cap < 100) & (q.control_mode == cm)]
            for du in sorted(p.duration_h.unique()):
                du = int(du)
                rr = ref.xs(float(du), level="duration_h").reindex([k for k in LOC])
                if rr.ufi.isna().any():
                    continue
                Bv[("ufi", pst, du)] = rr.ufi.to_numpy(float)
                Bv[("ufr", pst, du)] = rr.ufr_v.to_numpy(float)
                Bv[("rconn", pst, du)] = (-100.0 * rr.rconn).to_numpy(float)      # CSV unit: 100 x drop
                Bv[("wt", pst, du)] = rr.wt.to_numpy(float)
                for lv in LEVELS:
                    pp = p[(p.duration_h == du) & (p.cap == lv)].set_index("location").reindex([k for k in LOC])
                    if pp.ufi.isna().any():
                        continue
                    E[("ufi", pst, du, lv)] = (pp.ufi - rr.ufi).to_numpy(float)
                    E[("ufr", pst, du, lv)] = np.array([B.PCA.p.r05(x) - B.PCA.p.r05(y) for x, y in zip(pp.ufr_v, rr.ufr_v)])
                    E[("rconn", pst, du, lv)] = (pp.rconn - rr.rconn).to_numpy(float)
                    E[("wt", pst, du, lv)] = (pp.wt - rr.wt).to_numpy(float)
        Es[s], Bs[s] = E, Bv
    return m, Vs, Es, Bs


M, VS, ES, BS = load_new()
VS[42], ES[42], BS[42] = V42, E42, BV42


# ================================================================================================ cell rules
def six(V, mk, st, d):
    return np.array([V[(mk, st)][(c, d)] for c in CF], float)


def has(V, mk, st, d):
    try:
        six(V, mk, st, d); six(V, mk, "base", d)
        return True
    except KeyError:
        return False


def geff(s, mk, st, d):
    V = VS[s]
    return six(V, mk, st, d) - six(V, mk, "base", d) if has(V, mk, st, d) else None


def rule_b(mk, e):
    """final80.val on an array of changes: None = dash."""
    ch = np.abs(e) > THR[mk] + 1e-12
    if not ch.any():
        return None
    mm = float(e[ch].mean())
    return None if abs(B.half_up(mm, ND[mk])) <= THR[mk] + 1e-12 else mm


def gcell(s, mk, st, d):
    """Table 1 cell of seed s; 'NR' when the setting was not run at d in that seed."""
    e = geff(s, mk, st, d)
    return "NR" if e is None else rule_b(mk, e)


def gbase(s, mk, d):
    V = VS[s]
    try:
        return float(np.mean(six(V, mk, "base", d)))
    except KeyError:
        return None


def pcell(s, mk, st, du, lv):
    """Table 2 cell of seed s (pc_options_all + threshold dash), 'NR' when not run."""
    e = ES[s].get((mk, st, du, lv))
    if e is None:
        return "NR"
    old = dict(A_PC.THR); A_PC.THR["ufr"] = 2.0
    try:
        ch = A_PC.worse(mk, e) | A_PC.better(mk, e)
    finally:
        A_PC.THR.update(old)
    if not ch.any():
        return None
    raw = float(e[ch].mean())
    v = A_PC.p.half_up(raw, ND[mk])
    return None if v == 0 or abs(v) <= THR[mk] + 1e-12 else raw


def pbase(s, mk, st, du):
    b = BS[s].get((mk, st, du))
    return None if b is None else A_PC.base_str(mk, b)[1]


def pc_e_rule(mk, e):
    old = dict(A_PC.THR); A_PC.THR["ufr"] = 2.0
    try:
        ch = A_PC.worse(mk, e) | A_PC.better(mk, e)
    finally:
        A_PC.THR.update(old)
    if not ch.any():
        return None
    raw = float(e[ch].mean()); v = A_PC.p.half_up(raw, ND[mk])
    return None if v == 0 or abs(v) <= THR[mk] + 1e-12 else raw


# ================================================================================================ self checks
def selfcheck():
    n = 0
    for mk in ORDER:
        for st in SETS:
            for d in DUR:
                a, b = gcell(42, mk, st, d), F0.val(mk, st, d)
                assert (a is None and b is None) or (a not in (None, "NR") and b is not None and abs(a - b) < 1e-9), (mk, st, d, a, b)
                n += 1
    for k, c in O42["MB"].items():
        mk, st, du, lv = k
        v = pcell(42, mk, st, du, lv)
        if c["s"] == B.DASH:
            assert v is None, (k, v, c)
        else:
            assert v is not None and A_PC.p.half_up(v, ND[mk]) == c["v"], (k, v, c)
        n += 1
    for s in NEW:                                          # completeness of the new seeds
        for mk in ORDER:
            for d in DUR:
                assert has(VS[s], mk, "both", d), (s, mk, d)
            for st in ("relay_only", "shed_only"):
                for d in (12, 15, 18, 21, 24, 48, 60, 72, 96, 120):
                    assert has(VS[s], mk, st, d), (s, mk, st, d)
    return n


# ================================================================================================ statistics over seeds
def stats(vals):
    """vals: per seed value or None (dash = no change, counted as 0) or 'NR' (not run, left out)."""
    used = {s: (0.0 if v is None else float(v)) for s, v in vals.items() if v != "NR"}
    x = np.array(list(used.values()), float)
    o = dict(n=len(x), s42=used.get(42), mean=float(x.mean()), median=float(np.median(x)), lo=float(x.min()),
             hi=float(x.max()), sd=float(x.std(ddof=1)) if len(x) > 1 else np.nan,
             npos=int((x > 0).sum()), nneg=int((x < 0).sum()), nzero=int((x == 0).sum()), seeds=used)
    if len(x) > 1:
        from scipy import stats as sst
        h = float(sst.t.ppf(0.975, len(x) - 1) * o["sd"] / np.sqrt(len(x)))
        o.update(ci_lo=o["mean"] - h, ci_hi=o["mean"] + h)
    else:
        o.update(ci_lo=np.nan, ci_hi=np.nan)
    sgn = np.sign(o["mean"])
    o["agree"] = int((np.sign(x) == sgn).sum()) if sgn != 0 else int((x == 0).sum())
    o["opposite"] = int((np.sign(x) == -sgn).sum()) if sgn != 0 else 0
    return o


def gcell_stats(mk, st, d):
    o = stats({s: gcell(s, mk, st, d) for s in SEEDS})
    es = [geff(s, mk, st, d) for s in SEEDS]
    es = [e for e in es if e is not None]
    o["pooled"] = rule_b(mk, np.concatenate(es))
    o["cfgmean"] = rule_b(mk, np.mean(np.vstack(es), axis=0))
    return o


def pcell_stats(mk, st, du, lv):
    o = stats({s: pcell(s, mk, st, du, lv) for s in SEEDS})
    es = [ES[s].get((mk, st, du, lv)) for s in SEEDS]
    es = [e for e in es if e is not None]
    o["pooled"] = pc_e_rule(mk, np.concatenate(es))
    o["cfgmean"] = pc_e_rule(mk, np.mean(np.vstack(es), axis=0))
    return o


if __name__ == "__main__":
    print("self checks passed:", selfcheck(), "cells; censored runs set to the simulation end:", CENSORED)
    for mk in ORDER:
        for d in R7:
            o = gcell_stats(mk, "both", d)
            print(mk, d, "s42", None if o["s42"] is None else round(o["s42"], 2), "mean", round(o["mean"], 2),
                  "[", round(o["lo"], 2), round(o["hi"], 2), "] agree", o["agree"], "of", o["n"],
                  {SLAB[s]: round(v, 2) for s, v in o["seeds"].items()})
