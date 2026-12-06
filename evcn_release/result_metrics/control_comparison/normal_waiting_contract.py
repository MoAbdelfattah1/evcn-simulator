"""Exact normal-file selector and baseline WT statements."""
from __future__ import annotations
from pathlib import Path
import numpy as np
import pandas as pd
DAY_MIN=3

class _NormalLeaf:
    """Stands in for P1_NORMAL in the statements of lines 224-245: "<leaf> / 'charging_events.csv'" returns the charging
    events file present in the chosen normal leaf (plain csv first, then the full gz, then the slim gz; pandas infers
    gzip from the suffix). No file or link is created."""

    def __init__(self, leaf: Path):
        self.leaf = Path(leaf)
        self.used = None

    def __truediv__(self, name):
        if name != "charging_events.csv":
            raise KeyError(f"lines 224-245 asked for an unexpected file: {name}")
        for cand in ("charging_events.csv", "charging_events.csv.gz", "charging_events_slim.csv.gz"):
            p = self.leaf / cand
            if p.exists():
                self.used = p
                return p
        raise FileNotFoundError(self.leaf / name)


def normal_waiting_reference(leaf):
    fixed={}
    P1_NORMAL=_NormalLeaf(leaf)
    ce = pd.read_csv(
        P1_NORMAL / "charging_events.csv",
        usecols=[
            "day",
            "district_id",
            "start_time_h",
            "queue_wait_h",
            "reroute_travel_time_h",
        ],
    )
    for col in ("queue_wait_h", "reroute_travel_time_h"):
        ce[col] = (
            pd.to_numeric(ce[col], errors="coerce")
            .replace([np.inf, -np.inf], np.nan)
            .fillna(0.0)
        )
    ce = ce[(ce.day >= DAY_MIN) & (ce.district_id != 1)].copy()
    start = pd.to_numeric(ce.start_time_h, errors="coerce").fillna(0.0)
    ce["t30"] = ((ce.day - DAY_MIN) * 48 + np.floor(start * 2)).astype(int)
    ce["wt_min"] = (ce.queue_wait_h + ce.reroute_travel_time_h) * 60.0
    wt30 = float(ce.groupby(["district_id", "t30"]).wt_min.mean().median())
    fixed["wt"] = wt30
    return float(fixed["wt"]), str(P1_NORMAL.used)
