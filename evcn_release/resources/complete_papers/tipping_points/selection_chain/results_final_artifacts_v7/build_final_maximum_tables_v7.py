#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parent
SOURCE = (
    ROOT.parent
    / "results_decision_package_v4"
    / "data"
    / "all_180_maximum_values_v4.csv"
)
DATA = ROOT / "data"

DURATIONS = [
    3.0,
    6.0,
    7.5,
    9.0,
    12.0,
    15.0,
    18.0,
    21.0,
    24.0,
    36.0,
    48.0,
    60.0,
    72.0,
    96.0,
    120.0,
]
ALL_CONFIGS = [
    "D2",
    "D3",
    "D4",
    "D5",
    "D6",
    "D2+D3",
    "D3+D4",
    "D3+D5",
    "D4+D5",
    "D4+D6",
    "D5+D6",
    "D3+D4+D5",
]


def prepare_frame() -> pd.DataFrame:
    frame = pd.read_csv(SOURCE)
    expected_columns = {
        "duration_h",
        "configuration",
        "configuration_label",
        "connection_reliability_change",
        "waiting_time_change_min",
        "voltage_deviation_change_pu",
        "thermal_loading_change",
        "uf_increase_pct",
        "uf_recovery_days",
    }
    missing_columns = expected_columns.difference(frame.columns)
    if missing_columns:
        raise RuntimeError(f"Missing source columns: {sorted(missing_columns)}")

    expected_rows = {
        (duration, configuration)
        for duration in DURATIONS
        for configuration in ALL_CONFIGS
    }
    actual_rows = set(zip(frame["duration_h"], frame["configuration"]))
    if expected_rows != actual_rows:
        missing = expected_rows.difference(actual_rows)
        extra = actual_rows.difference(expected_rows)
        raise RuntimeError(
            f"Scenario grid mismatch: {len(missing)} missing, {len(extra)} extra"
        )

    frame = frame.copy()
    frame["uf_recovery_h"] = frame["uf_recovery_days"] * 24.0
    return frame


