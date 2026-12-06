#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""

from __future__ import annotations

import json
import subprocess
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parent
PAPER_ROOT = ROOT.parent
SOURCE = (
    PAPER_ROOT
    / "results_final_artifacts_v7"
    / "data"
    / "maximum_all180_with_recovery_hours_v7.csv"
)


CONFIGURATIONS = ["D3", "D4", "D5", "D6", "D4+D6", "D3+D4+D5"]
LABELS = {
    "D3": "D3 (I)",
    "D4": "D4 (R)",
    "D5": "D5 (C)",
    "D6": "D6 (R)",
    "D4+D6": "D4+D6 (R+R)",
    "D3+D4+D5": "D3+D4+D5 (I+R+C)",
}
METRICS = [
    ("connection_reliability_change", 2, "min"),
    ("waiting_time_change_min", 0, "max"),
    ("voltage_deviation_change_pu", 2, "max"),
    ("thermal_loading_change", 2, "max"),
    ("uf_increase_pct", 0, "max"),
    ("uf_recovery_h", 1, "max"),
]


def round_half_up(value: float, decimals: int) -> Decimal:
    quantum = Decimal("1").scaleb(-decimals)
    return Decimal(str(float(value))).quantize(quantum, rounding=ROUND_HALF_UP)


def format_number(
    value: float,
    decimals: int,
    *,
    signed: bool = True,
) -> str:
    rounded = round_half_up(value, decimals)
    if rounded == 0:
        return "0" if decimals == 0 else f"{0:.{decimals}f}"
    sign = "+" if signed and rounded > 0 else ""
    if decimals == 0:
        return f"{sign}{rounded:.0f}"
    return f"{sign}{rounded:.{decimals}f}"


def format_recovery(value: float) -> str:
    rounded = round_half_up(value, 1)
    if rounded == rounded.to_integral_value():
        return f"{rounded:.0f}"
    return f"{rounded:.1f}"


def rows_tex(frame: pd.DataFrame, durations: list[float]) -> str:
    indexed = frame.set_index(["duration_h", "configuration"])
    lines: list[str] = []

    for duration_index, duration in enumerate(durations):
        block = frame[frame["duration_h"].eq(duration)].set_index("configuration")
        worst = {
            column: float(
                block[column].min() if direction == "min" else block[column].max()
            )
            for column, _decimals, direction in METRICS
        }

        for configuration_index, configuration in enumerate(CONFIGURATIONS):
            row = indexed.loc[(duration, configuration)]
            duration_cell = (
                rf"\multirow{{6}}{{*}}{{\textbf{{{duration:g}\,h}}}}"
                if configuration_index == 0
                else ""
            )
            cells = [duration_cell, LABELS[configuration]]
            for column, decimals, _direction in METRICS:
                value = float(row[column])
                if column == "uf_recovery_h":
                    rendered = format_recovery(value)
                else:
                    rendered = format_number(value, decimals)
                if abs(value - worst[column]) < 1e-9:
                    rendered = rf"\textbf{{{rendered}}}"
                cells.append(rendered)
            ending = r"\\" if configuration_index == 5 else r"\\*"
            lines.append(" & ".join(cells) + ending)

        if duration_index != len(durations) - 1:
            lines.append(r"\midrule")

    return "\n".join(lines)


def header() -> str:
    return r"""
\toprule
\textbf{Outage} & \textbf{Outage} &
\multicolumn{2}{c}{$\Delta$ \textbf{Driver service}} &
\multicolumn{2}{c}{$\Delta$ \textbf{Grid stress}} &
\multicolumn{2}{c}{\textbf{Utilisation factor}}\\
\cmidrule(lr){3-4}\cmidrule(lr){5-6}\cmidrule(lr){7-8}
\textbf{length} & \textbf{location} &
\shortstack[c]{\textbf{Reliability}\\\textbf{drop}} &
\shortstack[c]{\textbf{Waiting}\\\textbf{rise (min)}} &
\shortstack[c]{\textbf{Voltage}\\\textbf{rise (p.u.)}} &
\shortstack[c]{\textbf{Thermal}\\\textbf{rise (TLR)}} &
\shortstack[c]{\textbf{UF increase}\\\textbf{(\%)}} &
\shortstack[c]{\textbf{UF recovery}\\\textbf{(h)}}\\
\midrule
""".strip()


