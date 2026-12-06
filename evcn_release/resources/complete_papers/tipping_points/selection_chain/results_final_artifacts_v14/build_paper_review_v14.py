#!/usr/bin/env python3
"""Calculation part of an original analysis script. Its figure, table layout and option sheet code is not part of this release."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
PAPER_ROOT = ROOT.parent
V10_SCRIPT = (
    PAPER_ROOT
    / "results_final_artifacts_v10"
    / "build_paper_review_v10.py"
)

PREVIEW_DIR = ROOT / "previews"

PAGE_ONE_DURATIONS = [3.0, 6.0, 9.0, 12.0, 15.0, 18.0, 21.0]
PAGE_TWO_DURATIONS = [24.0, 36.0, 48.0, 60.0, 72.0, 96.0, 120.0]
TABLE_DURATIONS = PAGE_ONE_DURATIONS + PAGE_TWO_DURATIONS


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V10 = load_module("review_v10", V10_SCRIPT)
V10.PREVIEW_DIR = PREVIEW_DIR


def select_table_data() -> pd.DataFrame:
    source = pd.read_csv(V10.V9.SOURCE)
    frame = source[
        source["duration_h"].isin(TABLE_DURATIONS)
        & source["configuration"].isin(V10.V9.CONFIGURATIONS)
    ].copy()
    frame["configuration_label"] = frame["configuration"].map(V10.V9.LABELS)

    expected = {
        (duration, configuration)
        for duration in TABLE_DURATIONS
        for configuration in V10.V9.CONFIGURATIONS
    }
    actual = set(zip(frame["duration_h"], frame["configuration"]))
    if actual != expected:
        raise RuntimeError(
            f"Selected grid mismatch: {len(expected - actual)} missing, "
            f"{len(actual - expected)} extra"
        )

    order = {
        value: index for index, value in enumerate(V10.V9.CONFIGURATIONS)
    }
    frame["_configuration_order"] = frame["configuration"].map(order)
    frame = frame.sort_values(["duration_h", "_configuration_order"])
    return frame.drop(columns="_configuration_order")


def caption_v14() -> str:
    return (
        r"\textbf{Impact of outage location and duration on service quality, "
        r"grid stress, and utilisation.} Rows show selected outage scenarios "
        r"across residential (R), industrial (I), and commercial (C) districts. "
        r"D3 is the major industrial district and reproduces the outage location "
        r"used in the reference study; D4 is the largest residential district, "
        r"while D6 provides the second residential case needed to compare each "
        r"district separately with their compound outage; D5 is the only "
        r"commercial district; and D3+D4+D5 combines all three land-use types. "
        r"The selected durations show short outages from 3 to 21 hours and "
        r"prolonged outages from 24 to 120 hours; the supplementary table reports "
        r"all 180 scenarios. Service and grid columns report the largest "
        r"deterioration from their normal-operation medians: connection "
        r"reliability decreases, while waiting time, voltage deviation, and "
        r"thermal loading increase. The increase in utilisation factor is "
        r"measured relative to its matched normal profile, and its recovery is "
        r"the time after power restoration until utilisation returns to its "
        r"normal range. Bold marks "
        r"the largest deterioration within each outage-length block for each "
        r"indicator."
    )


def how_to_read_v14() -> str:
    return (
        r"\textbf{How to read:} Within an outage-length block, compare the six "
        r"rows to see how outage location and land use change the impact. Down the "
        r"table, follow one configuration to compare short and prolonged outages. "
        r"A negative reliability value is a drop; the remaining change columns "
        r"report increases. The normal-operation medians are 0.95 for connection "
        r"reliability, 0 minutes for waiting time, 0.01 p.u. for nodal voltage "
        r"deviation, and 0.47 for thermal loading. For utilisation factor, 0\% "
        r"represents the matched normal profile. Recovery is reported in hours."
    )


def table_body(frame) -> str:
    return rf"""
\begingroup
\scriptsize
\setlength{{\tabcolsep}}{{2.2pt}}
\renewcommand{{\arraystretch}}{{1.10}}
\begin{{longtable}}{{@{{\extracolsep{{\fill}}}}llrrrrrr@{{}}}}
\caption{{{caption_v14()}}}\label{{tab:table3_v14}}\\
{V10.V9.header()}
\endfirsthead
\multicolumn{{8}}{{l}}{{\textbf{{Table \thetable\ (continued).}} Impact of outage
location and duration on service quality, grid stress, and utilisation.}}\\[2pt]
{V10.V9.header()}
\endhead
\midrule
\multicolumn{{8}}{{r}}{{Continued on the next page}}\\
\endfoot
\bottomrule
\endlastfoot
{V10.V9.rows_tex(frame, PAGE_ONE_DURATIONS)}
\noalign{{\penalty -10000}}
{V10.V9.rows_tex(frame, PAGE_TWO_DURATIONS)}
\end{{longtable}}
\endgroup

{{\footnotesize\raggedright {how_to_read_v14()}\par}}
"""


