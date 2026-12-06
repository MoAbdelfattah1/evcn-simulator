#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

os.environ.setdefault("XDG_CACHE_HOME", __import__("tempfile").gettempdir())


import numpy as np
import pandas as pd


ROOT = Path(os.environ["TIPPING_RECORDED_RUNS"])
COMBO_HOLD = Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"unused_combo_hold"
SEARCH_ROOTS = [ROOT, COMBO_HOLD]
OUT = Path(os.environ["TIPPING_CALCULATION_OUTPUT"])/"table_options"

PRIORITY = ["GAPNEW", "A2_", "E", "D1_tip", "D2_combo", "UNI_", "COMBO_"]
SINGLE_LOCATIONS = [(2,), (3,), (4,), (5,), (6,)]
COMPOUND_LOCATIONS = [(2, 3), (3, 4), (3, 5), (4, 5), (4, 6), (5, 6), (3, 4, 5)]
ALL_LOCATIONS = SINGLE_LOCATIONS + COMPOUND_LOCATIONS


def priority(name: str) -> int:
    for idx, prefix in enumerate(PRIORITY):
        if name.startswith(prefix):
            return idx
    return len(PRIORITY)


def districts_from_name(name: str) -> tuple[int, ...]:
    return tuple(sorted(set(int(x) for x in re.findall(r"d([2-6])(?=_|$)", name))))


def build_registry() -> dict[tuple[tuple[int, ...], float], Path]:
    registry: dict[tuple[tuple[int, ...], float], Path] = {}
    for search_root in SEARCH_ROOTS:
        if not search_root.exists():
            continue
        for folder in os.listdir(search_root):
            path = search_root / folder
            if (
                not path.is_dir()
                or folder.startswith("._")
                or "normal" in folder
                or "tang" in folder
                or folder.startswith("B")
                or not (path / "aggregated_metrics.csv").exists()
            ):
                continue
            districts = districts_from_name(folder)
            if not districts:
                continue
            duration = float(
                pd.read_csv(path / "aggregated_metrics.csv", usecols=["outage_duration_h"])
                .outage_duration_h.iloc[0]
            )
            key = (districts, duration)
            if key not in registry or priority(folder) < priority(registry[key].name):
                registry[key] = path
    return registry


def outage_timing(path: Path) -> tuple[int, float, float]:
    cfg = json.load(open(path / "config_snapshot.json", encoding="utf-8"))["outage"]
    return int(cfg.get("injection_day", 3)), float(cfg.get("outage_start_hour", 12.0)), float(
        cfg["outage_duration_h"]
    )


def loc_label(districts: tuple[int, ...]) -> str:
    return "+".join(f"D{d}" for d in districts)


