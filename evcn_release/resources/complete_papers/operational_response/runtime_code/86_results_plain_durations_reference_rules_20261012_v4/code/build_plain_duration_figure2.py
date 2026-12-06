from __future__ import annotations
import os, sys, ast, inspect, json, re, hashlib
from pathlib import Path
OUT = Path(__file__).resolve().parents[1]
OPS = OUT.parent
SRC = OPS / "80_own_seed_normal_20261012"
# Redirect the historical read to the corrected own-normal measurement file.
import pandas as pd
OLD = os.path.realpath(OPS / "72_seed_options_20261008/data/seed_runs_measures.csv")
NEW = SRC / "data/seed_runs_measures_own_normal.csv"
read_original = pd.read_csv
redirects = []
def corrected_read(path, *args, **kwargs):
    if isinstance(path, (str, os.PathLike)) and os.path.realpath(path) == OLD:
        redirects.append(str(path))
        path = NEW
    return read_original(path, *args, **kwargs)
pd.read_csv = corrected_read
# Refuse all historical writes, including writes from imported generators.
allowed = [os.path.realpath(p) for p in (OUT, __import__("tempfile").gettempdir(), os.path.realpath(__import__("tempfile").gettempdir()),
    Path.home()/".matplotlib", Path.home()/"Library/Caches", Path.home()/".cache")]
wf = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
def permitted(path):
    if isinstance(path, int): return True
    p = os.path.realpath(os.fsdecode(path))
    return any(p == a or p.startswith(a + os.sep) for a in allowed)
def hook(event, args):
    if event == "open" and len(args) >= 3:
        path, mode, flags = args[:3]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & wf)
        if writing and path is not None and not permitted(path):
            raise PermissionError(f"Historical write refused: {path}")
    elif event == "os.mkdir" and args:
        if not os.path.isdir(args[0]) and not permitted(args[0]):
            raise PermissionError(f"Historical mkdir refused: {args[0]}")
    elif event in ("os.remove", "os.rmdir", "os.rename", "os.replace", "shutil.rmtree") and args:
        if not permitted(args[0]): raise PermissionError(f"Historical mutation refused: {args[0]}")
sys.addaudithook(hook)
sys.path.insert(0, str(OPS / "78_partial_charging_options_20261009/code"))
import pc78 as P
M, S, np = P.M, P.S, P.np
E72, B = M.E72, M.B
SEEDS, REV, R4 = S.SEEDS, P.REV, P.R4

assert redirects, "Corrected measurement read did not occur"


