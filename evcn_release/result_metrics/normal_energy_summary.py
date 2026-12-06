"""Shared original location-sum, pandas summary and Figure 8 display rules."""
from __future__ import annotations
import numpy as np

STATISTICS = ("mean_mwh_per_day", "minimum_mwh_per_day", "maximum_mwh_per_day")


def summarise_locations(locations):
    """Sum home/work/public MWh in their original order and summarise daily rows.

    Each row is one run-day. The extrema describe daily totals, not a confidence
    interval or a range of replication means. Display labels use the renderer's
    zero-decimal formatting; the unrounded statistics remain in the result.
    """
    locations = locations.loc[:, ["home", "work", "public"]]
    if locations.empty or not np.isfinite(locations.to_numpy(dtype=float)).all() or (locations < 0).any().any():
        raise ValueError("Daily charging energy must be nonempty, finite and nonnegative.")
    totals = locations.sum(axis=1)
    result = dict(zip(STATISTICS, (float(totals.mean()), float(totals.min()), float(totals.max()))))
    for key in STATISTICS:
        result["display_" + key] = f"{result[key]:.0f}"
    return totals, result
