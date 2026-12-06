"""Exact pure measurement functions extracted from the published-results chain."""
from __future__ import annotations
import io
import numpy as np
import pandas as pd
from typing import Any

DAY_MIN = 3

UF_FLOOR = 0.05

SMOOTH_WINDOW_BINS = 12       # 12 x 30 min = 6 h, centered rolling median

RECOVERY_BAND_PCT = 40.0

RECOVERY_SUSTAIN_BINS = 48    # 48 x 30 min = 24 h

AGG_COLS = [
    "day",
    "day_type",
    "time_bin",
    "district_id",
    "hour_of_day",
    "uf",
    "r_conn_erlang_b",
    "nvd_delta",
    "tlr",
]

def smooth(values: np.ndarray, window: int = SMOOTH_WINDOW_BINS) -> np.ndarray:
    """The tipping point study exact centered rolling median with min_periods=1 and lower clip."""
    return (
        pd.Series(values, dtype=float)
        .rolling(window, center=True, min_periods=1)
        .median()
        .clip(lower=0.0)
        .to_numpy()
    )

def add_legacy_weekend_profile(profile: pd.DataFrame) -> pd.DataFrame:
    """Add a generic weekend profile for older runs that predate Sunday-aware labels.

    The normal uses separate ``saturday`` and ``sunday`` labels, whereas a
    subset of otherwise valid corrected Operational Response runs writes ``weekend``. Their matched
    reference is the equally weighted mean of those two normal-day profiles.
    Original saturday/sunday/weekday rows remain untouched.
    """
    weekend_parts = profile[profile.day_type.isin(["saturday", "sunday"])]
    if weekend_parts.empty:
        return profile
    weekend = (
        weekend_parts.groupby(["time_bin", "district_id"], as_index=False)
        .tipping_base_uf.mean()
    )
    weekend.insert(0, "day_type", "weekend")
    combined = pd.concat([profile, weekend], ignore_index=True)
    if combined.duplicated(["day_type", "time_bin", "district_id"]).any():
        raise AssertionError("Duplicate matched-normal UF profile keys after weekend harmonization")
    return combined

def fixed_and_profile_from_aggregate(data: bytes) -> tuple[pd.DataFrame, dict[str, float]]:
    """Apply the tipping point study's normal-run aggregation convention to one aggregate CSV."""
    agg = pd.read_csv(
        io.BytesIO(data),
        usecols=[
            "day",
            "day_type",
            "time_bin",
            "district_id",
            "uf",
            "r_conn_erlang_b",
            "nvd_delta",
            "tlr",
        ],
    )
    agg = agg[(agg.day >= DAY_MIN) & (agg.district_id != 1)].copy()
    agg["nvd_clean"] = agg.nvd_delta.where(agg.nvd_delta < 0.99)
    profile = (
        agg.groupby(["day_type", "time_bin", "district_id"], as_index=False)
        .uf.mean()
        .rename(columns={"uf": "tipping_base_uf"})
    )
    profile = add_legacy_weekend_profile(profile)
    fixed = {
        "rconn": float(agg.r_conn_erlang_b.median()),
        "nvd": float(agg.nvd_clean.median()),
        "tlr": float(agg.tlr.median()),
    }
    return profile, fixed

def receiving_scope(df: pd.DataFrame, outaged: set[int]) -> pd.DataFrame:
    return df[
        (df.day >= DAY_MIN)
        & (df.district_id != 1)
        & (~df.district_id.isin(outaged))
    ].copy()

def compute_uf(
    receiving: pd.DataFrame,
    cfg: dict,
    uf_profile: pd.DataFrame,
) -> dict[str, Any]:
    outage = cfg.get("outage", {})
    outage_enabled = bool(outage.get("enabled", False))
    duration = float(outage.get("outage_duration_h", 0.0) or 0.0)
    injection_day = int(outage.get("injection_day", DAY_MIN) or DAY_MIN)
    start_hour = float(outage.get("outage_start_hour", 0.0) or 0.0)

    a = receiving.merge(
        uf_profile,
        on=["day_type", "time_bin", "district_id"],
        how="left",
        validate="many_to_one",
    )
    if a.tipping_base_uf.isna().any():
        missing = a.loc[a.tipping_base_uf.isna(), ["day_type", "time_bin", "district_id"]].drop_duplicates()
        raise AssertionError(f"UF matched-normal keys missing: {missing.head(10).to_dict('records')}")

    if outage_enabled:
        a["rel_h"] = (a.day - injection_day) * 24.0 + a.hour_of_day - start_hour
        a = a[a.rel_h >= 0.0].copy()
    else:
        # Normal/reference rows have no restoration clock. Retain the shared day>=3 scope for magnitude only.
        a["rel_h"] = (a.day - DAY_MIN) * 24.0 + a.hour_of_day

    a["uf_increase_pct_raw"] = (
        (a.uf - a.tipping_base_uf) / a.tipping_base_uf.clip(lower=UF_FLOOR) * 100.0
    ).clip(lower=0.0)
    if a.empty:
        return {
            "uf_peak_pct": np.nan,
            "uf_recovery_h": np.nan,
            "uf_recovered": False,
            "uf_right_censored": bool(outage_enabled),
            "uf_recovery_status": "right_censored" if outage_enabled else "not_applicable",
        }

    # Exact the tipping point study curve(): worst receiving district at each half-hour, then one centered median.
    idx = a.groupby("rel_h").uf_increase_pct_raw.idxmax()
    worst = a.loc[
        idx,
        [
            "rel_h",
            "uf_increase_pct_raw",
            "district_id",
            "uf",
            "tipping_base_uf",
            "day",
            "day_type",
            "time_bin",
            "hour_of_day",
        ],
    ].sort_values("rel_h")
    t = worst.rel_h.to_numpy(float)
    raw = worst.uf_increase_pct_raw.to_numpy(float)
    once = smooth(raw)
    peak_once = int(np.nanargmax(once))

    normal_raw = float(worst.tipping_base_uf.iloc[peak_once])
    reached_raw = float(worst.uf.iloc[peak_once])
    result: dict[str, Any] = {
        "uf_peak_pct": float(once[peak_once]),
        "uf_peak_pct_raw_unsmoothed": float(np.nanmax(raw)),
        "uf_normal_at_peak_raw": normal_raw,
        "uf_reached_at_peak_raw": reached_raw,
        "uf_delta_abs_at_peak_raw": reached_raw - normal_raw,
        "uf_delta_pct_at_peak_raw": float(worst.uf_increase_pct_raw.iloc[peak_once]),
        "uf_peak_receiving_district": int(worst.district_id.iloc[peak_once]),
        "uf_peak_rel_outage_start_h": float(t[peak_once]),
        "uf_peak_after_restoration_h": float(t[peak_once] - duration) if outage_enabled else np.nan,
        "uf_curve_n_bins": int(len(worst)),
        "uf_available_post_restoration_h": (
            max(0.0, float(t[-1] - duration)) if outage_enabled else np.nan
        ),
    }

    if not outage_enabled:
        result.update(
            uf_recovery_h=np.nan,
            uf_recovery_days=np.nan,
            uf_recovered=False,
            uf_right_censored=False,
            uf_recovery_status="not_applicable",
            uf_recovery_evaluable=False,
        )
        return result

    # Exact the tipping point study envelope_recovery([curve], duration): second centered median,
    # global-peak search, strict <40% band, and 48 consecutive half-hour samples.
    twice = smooth(once)
    peak_twice = int(np.nanargmax(twice))
    recovery_raw: float | None = None
    for pos in range(peak_twice, len(twice) - RECOVERY_SUSTAIN_BINS + 1):
        if np.nanmax(twice[pos : pos + RECOVERY_SUSTAIN_BINS]) < RECOVERY_BAND_PCT:
            recovery_raw = float(t[pos] - duration)
            break
    if recovery_raw is None:
        result.update(
            uf_recovery_h=np.nan,
            uf_recovery_days=np.nan,
            uf_recovered=False,
            uf_right_censored=True,
            uf_recovery_status="right_censored",
            uf_recovery_evaluable=(len(twice) - peak_twice >= RECOVERY_SUSTAIN_BINS),
        )
    else:
        recovery = max(0.0, recovery_raw)
        result.update(
            uf_recovery_h=recovery,
            uf_recovery_days=recovery / 24.0,
            uf_recovered=True,
            uf_right_censored=False,
            uf_recovery_status="recovered",
            uf_recovery_evaluable=True,
        )
    return result

def compute_one_aggregate(
    data: bytes,
    cfg: dict,
    p2_uf_profile: pd.DataFrame,
    p2_fixed: dict[str, float],
    p1_uf_profile: pd.DataFrame,
    p1_fixed: dict[str, float],
) -> dict[str, Any]:
    a = pd.read_csv(io.BytesIO(data), usecols=AGG_COLS)
    outage = cfg.get("outage", {})
    outaged = set(int(x) for x in outage.get("outage_districts", [])) if outage.get("enabled", False) else set()
    recv = receiving_scope(a, outaged)
    if recv.empty:
        raise AssertionError("No rows remain in the tipping point study receiving-network scope")

    rconn_reached = float(recv.r_conn_erlang_b.min())
    nvd_clean = pd.to_numeric(recv.nvd_delta, errors="coerce").where(recv.nvd_delta < 0.99)
    nvd_reached = float(nvd_clean.max())
    tlr_reached = float(recv.tlr.max())
    result = {
        # Canonical Operational Response result: its corrected A1 normal, aggregated exactly as in the Tipping Points analysis.
        "rconn_normal": p2_fixed["rconn"],
        "rconn_reached": rconn_reached,
        "rconn_delta_signed": rconn_reached - p2_fixed["rconn"],
        "rconn_drop_positive": p2_fixed["rconn"] - rconn_reached,
        "nvd_normal": p2_fixed["nvd"],
        "nvd_reached": nvd_reached,
        "nvd_delta_signed": nvd_reached - p2_fixed["nvd"],
        "nvd_rise_positive": nvd_reached - p2_fixed["nvd"],
        "tlr_normal": p2_fixed["tlr"],
        "tlr_reached": tlr_reached,
        "tlr_delta_signed": tlr_reached - p2_fixed["tlr"],
        "tlr_rise_positive": tlr_reached - p2_fixed["tlr"],
        # Parallel continuity columns: same Operational Response reached values, normal constants of the Tipping Points analysis.
        "tipping_ref_rconn_normal": p1_fixed["rconn"],
        "tipping_ref_rconn_reached": rconn_reached,
        "tipping_ref_rconn_delta_signed": rconn_reached - p1_fixed["rconn"],
        "tipping_ref_rconn_drop_positive": p1_fixed["rconn"] - rconn_reached,
        "tipping_ref_nvd_normal": p1_fixed["nvd"],
        "tipping_ref_nvd_reached": nvd_reached,
        "tipping_ref_nvd_delta_signed": nvd_reached - p1_fixed["nvd"],
        "tipping_ref_nvd_rise_positive": nvd_reached - p1_fixed["nvd"],
        "tipping_ref_tlr_normal": p1_fixed["tlr"],
        "tipping_ref_tlr_reached": tlr_reached,
        "tipping_ref_tlr_delta_signed": tlr_reached - p1_fixed["tlr"],
        "tipping_ref_tlr_rise_positive": tlr_reached - p1_fixed["tlr"],
        "receiving_rows_n": int(len(recv)),
        "receiving_districts_n": int(recv.district_id.nunique()),
    }
    result.update(compute_uf(recv, cfg, p2_uf_profile))
    p1_uf = compute_uf(recv, cfg, p1_uf_profile)
    result.update({f"tipping_ref_{key}": value for key, value in p1_uf.items()})
    return result
