"""Exact WT30 functions; no historical import-time I/O."""
from __future__ import annotations
import io
from pathlib import Path
import numpy as np
import pandas as pd

DAYMIN = 3

USE = ["day", "district_id", "start_time_h", "queue_wait_h", "reroute_travel_time_h"]

def read_ce(b, exclude):
    ce = pd.read_csv(io.BytesIO(b) if isinstance(b, (bytes, bytearray)) else b,
                     usecols=lambda c: c in USE)
    for c in ("queue_wait_h", "reroute_travel_time_h"):
        ce[c] = pd.to_numeric(ce[c], errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
    ce["district_id"] = pd.to_numeric(ce["district_id"], errors="coerce")
    ce["day"] = pd.to_numeric(ce["day"], errors="coerce")
    ce = ce[(ce.day >= DAYMIN) & (ce.district_id != 1) & (~ce.district_id.isin(exclude))].copy()
    st = pd.to_numeric(ce.start_time_h, errors="coerce").fillna(0.0)
    ce["t30"] = ((ce.day - DAYMIN) * 48 + np.floor(st * 2)).astype(int)
    ce["wmin"] = (ce.queue_wait_h + ce.reroute_travel_time_h) * 60.0
    return ce

def wt_reached_min(ce_path: Path, exclude: set[int]) -> tuple[float, float]:
    """streaming_wt.py worker branch, verbatim: max over (district,t30) of mean event minutes."""
    ce = read_ce(ce_path, exclude)
    if not len(ce):
        return float("nan"), float("nan")
    g = ce.groupby(["district_id", "t30"]).wmin.mean()
    return float(g.max()), float(ce.wmin.quantile(0.90))
