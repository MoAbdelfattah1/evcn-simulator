#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""

from __future__ import annotations

import json
import pickle
import subprocess
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

MAX_CACHE = Path(
    "<original_project_folder>/PhD_Thesis_Papers_20260531/"
    "1_Tipping_TippingPoints/figures_NEWENGINE_FINAL/key_results/"
    "revision/r2_v1/tables_v9_cache.pkl"
)
RECOVERY_CACHE = Path(
    "<original_home>/Downloads/Tipping/tipping_work/"
    "figure_pipeline/figures_NEWENGINE_FINAL/key_results/revision/"
    "recovery_v1/recovery_cache.pkl"
)
UF_CSV = DATA / "uf180_smoothed_verified.csv"

DURATIONS = [
    3.0, 6.0, 7.5, 9.0, 12.0, 15.0, 18.0, 21.0,
    24.0, 36.0, 48.0, 60.0, 72.0, 96.0, 120.0,
]
ALL_CONFIGS = [
    (2,), (3,), (4,), (5,), (6,),
    (2, 3), (3, 4), (3, 5), (4, 5), (4, 6), (5, 6), (3, 4, 5),
]

LAND_USE = {2: "I", 3: "I", 4: "R", 5: "C", 6: "R"}


def config_key(config: tuple[int, ...]) -> str:
    return "+".join(f"D{district}" for district in config)


def config_label(config: tuple[int, ...]) -> str:
    districts = config_key(config)
    uses = "+".join(LAND_USE[district] for district in config)
    return f"{districts} ({uses})"


def load_maximum_frame() -> tuple[pd.DataFrame, dict]:
    cache_data, normal, normal_wait, durations = pickle.load(MAX_CACHE.open("rb"))
    recovery = pickle.load(RECOVERY_CACHE.open("rb"))
    if sorted(float(value) for value in durations) != DURATIONS:
        raise RuntimeError("The v54 cache does not contain the expected 15 durations.")

    uf = pd.read_csv(UF_CSV)
    uf_index = uf.set_index(["config", "duration_h"])

    expected = {
        (configuration, duration)
        for configuration in ALL_CONFIGS
        for duration in DURATIONS
    }
    if expected.difference(cache_data):
        raise RuntimeError("The v54 maximum cache does not contain all 180 scenarios.")
    if expected.difference(recovery):
        raise RuntimeError("The recovery cache does not contain all 180 scenarios.")

    rows: list[dict] = []
    for duration in DURATIONS:
        for configuration in ALL_CONFIGS:
            cell = cache_data[(configuration, duration)]
            uf_row = uf_index.loc[(config_key(configuration), duration)]
            rows.append(
                {
                    "duration_h": duration,
                    "configuration": config_key(configuration),
                    "configuration_label": config_label(configuration),
                    "connection_reliability_change": float(cell["rconn"][0]),
                    "waiting_time_change_min": float(cell["wt_30"][0]),
                    "voltage_deviation_change_pu": float(cell["nvd"][0]),
                    "thermal_loading_change": float(cell["tlr"][0]),
                    "uf_increase_pct": float(uf_row["smoothed_uf_peak_pct"]),
                    "uf_recovery_days": float(recovery[(configuration, duration)]),
                }
            )

    references = {
        "maximum_table": {
            "connection_reliability_normal_median": float(normal["rconn"]),
            "waiting_time_normal_median_min": float(normal_wait["wt_30"]),
            "voltage_deviation_normal_median_pu": float(normal["nvd"]),
            "thermal_loading_normal_median": float(normal["tlr"]),
        }
    }
    return pd.DataFrame(rows), references


