from __future__ import annotations

import hashlib
import math
from typing import Iterable, Sequence

import numpy as np

SOC_CLASSES = ("critical", "low", "medium", "high")
SERVICE_TIERS = ("full", "partial_80", "partial_50", "defer")
DISTRICTS = (1, 2, 3, 4, 5, 6)


def soc_class_for_percent(
    soc_percent: float,
    boundaries: Sequence[float] | None = None,
) -> str:
    """Map SOC percent to the four EVCAR service classes."""
    value = float(soc_percent)
    if not math.isfinite(value):
        raise ValueError("soc_percent must be finite")
    low, medium, high = tuple(float(x) for x in (boundaries or (20.0, 40.0, 70.0)))
    if not (0.0 <= low <= medium <= high <= 100.0):
        raise ValueError("SOC boundaries must be ordered within [0, 100]")
    if value < low:
        return "critical"
    if value < medium:
        return "low"
    if value < high:
        return "medium"
    return "high"


def validate_probability_matrix(
    matrix: Sequence[Sequence[float]],
    rows: int,
    cols: int,
    *,
    name: str = "matrix",
    atol: float = 1e-8,
) -> np.ndarray:
    arr = np.asarray(matrix, dtype=float)
    if arr.shape != (int(rows), int(cols)):
        raise ValueError(f"{name} must have shape {(rows, cols)}, got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    if np.any(arr < -atol):
        raise ValueError(f"{name} contains negative probabilities")
    arr = np.where(arr < 0.0, 0.0, arr)
    row_sums = arr.sum(axis=1)
    if not np.allclose(row_sums, 1.0, atol=atol):
        raise ValueError(f"{name} rows must sum to 1.0")
    return arr


def deterministic_u01(seed: int, *parts: object) -> float:
    """Stable deterministic draw in [0, 1) without consuming simulator RNG."""
    key = "|".join([str(int(seed)), *[str(part) for part in parts]])
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], "big", signed=False)
    return value / float(1 << 64)


def choose_index(probabilities: Sequence[float], u01: float) -> int:
    probs = np.asarray(probabilities, dtype=float)
    if probs.ndim != 1 or probs.size == 0:
        raise ValueError("probabilities must be a non-empty vector")
    if not np.all(np.isfinite(probs)) or np.any(probs < -1e-12):
        raise ValueError("probabilities must be finite and non-negative")
    total = float(probs.sum())
    if total <= 0.0:
        raise ValueError("probabilities must have positive mass")
    probs = probs / total
    threshold = min(max(float(u01), 0.0), np.nextafter(1.0, 0.0))
    return int(np.searchsorted(np.cumsum(probs), threshold, side="right"))


def service_alpha_continuous(probs: Sequence[float], draw_u01: float) -> float:
    """Sample a continuous alpha from a probability row over an alpha grid.

    Probabilities of length L are interpreted as a distribution over the
    L-level evenly-spaced alpha grid in [0, 1] (e.g. L=11 -> 0.0, 0.1, ..., 1.0).
    Returns a finite alpha in [0, 1].
    """
    arr = np.asarray(probs, dtype=float)
    if arr.ndim != 1 or arr.size < 2:
        raise ValueError("alpha-grid probabilities must be a vector of length >= 2")
    grid = np.linspace(0.0, 1.0, num=int(arr.size))
    idx = choose_index(arr, draw_u01)
    value = float(grid[int(idx)])
    if not math.isfinite(value):
        raise ValueError("sampled alpha is not finite")
    return min(max(value, 0.0), 1.0)


def alpha_vector_from_config(evcar_cfg: dict) -> tuple[float, float, float, float] | None:
    """Parse `evcar.alpha_vector` (4-tuple in [0, 1]) if present.

    Accepts a list/tuple of length 4, or a comma-separated string. Returns
    None if the config does not include the key. Used for the continuous-alpha
    code path; absence of the key keeps the old tier-based behavior intact.
    """
    raw = evcar_cfg.get("alpha_vector")
    if raw is None:
        return None
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
    else:
        parts = list(raw)
    if len(parts) != 4:
        raise ValueError("evcar.alpha_vector must have 4 entries (critical, low, medium, high)")
    values = tuple(float(p) for p in parts)
    for v in values:
        if not (0.0 <= v <= 1.0) or not math.isfinite(v):
            raise ValueError("evcar.alpha_vector entries must be finite in [0, 1]")
    return values  # type: ignore[return-value]


def filter_target_districts(
    candidate_districts: Iterable[int] | None,
    outage_districts: Iterable[int] | None = None,
    all_districts: Sequence[int] = DISTRICTS,
) -> list[int]:
    base = list(all_districts if candidate_districts is None else candidate_districts)
    outage = {int(d) for d in (outage_districts or [])}
    filtered = sorted({int(d) for d in base if int(d) not in outage})
    return filtered


def recovery_active(
    config: dict,
    day: int,
    hour_in_day: float,
    *,
    system_state: dict | None = None,
) -> bool:
    """Activation gate for EVCAR.

    The default gate activates from outage onset through outage end plus the
    configured recovery horizon. It can be forced on for pure unit tests or
    disabled experiments via ``activation.always_on``. When
    ``activation.persistent_window_bins`` is configured (§4.4 patch), the
    upper bound is replaced by a persistent-recovery gate that closes only
    after every monitored metric has been below threshold for W consecutive
    bins. This needs ``system_state['recovery_window_open']`` to be supplied
    by the simulator master loop.
    """
    evcar_cfg = config.get("evcar") or {}
    if not bool(evcar_cfg.get("enabled", False)):
        return False
    activation = evcar_cfg.get("activation") or {}
    if bool(activation.get("always_on", False)):
        return True
    if not bool(activation.get("enabled", True)):
        return False
    outage_cfg = config.get("outage") or {}
    if not bool(outage_cfg.get("enabled", False)):
        return False
    injection_day = int(outage_cfg.get("injection_day", 0))
    outage_start_h = float(outage_cfg.get("outage_start_hour", 0.0))
    outage_duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    activation_delay_h = float(activation.get("activation_delay_h", 0.0))
    elapsed_h = (int(day) - injection_day) * 24.0 + float(hour_in_day) - outage_start_h
    if elapsed_h < activation_delay_h:
        return False
    persistent_w = activation.get("persistent_window_bins")
    if persistent_w is not None and isinstance(system_state, dict):
        # §4.4 persistent-recovery gate. The simulator master loop is
        # expected to populate `recovery_window_open` (bool) and
        # `time_since_outage_start_h` (float). The simulator computes the
        # bool by tracking metric histories. When the master loop is
        # unavailable (unit tests), fall back to the time-based gate below.
        if bool(system_state.get("recovery_window_open", True)):
            return True
        return False
    recovery_horizon_h = float(activation.get("recovery_horizon_h", outage_duration_h))
    return elapsed_h <= outage_duration_h + recovery_horizon_h


def outage_relative_hour(config: dict, day: int, hour_in_day: float) -> float | None:
    outage_cfg = config.get("outage") or {}
    if not bool(outage_cfg.get("enabled", False)):
        return None
    injection_day = int(outage_cfg.get("injection_day", 0))
    outage_start_h = float(outage_cfg.get("outage_start_hour", 0.0))
    return (int(day) - injection_day) * 24.0 + float(hour_in_day) - outage_start_h


def elevated_window_end_h(config: dict) -> float:
    outage_cfg = config.get("outage") or {}
    duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    behaviour = config.get("outage_behaviour") or {}
    if duration_h < 24.0:
        multiplier = float(behaviour.get("elevated_window_multiplier_below_24h", 1.5))
    elif duration_h <= 48.0:
        multiplier = float(behaviour.get("elevated_window_multiplier_24_48h", 1.7))
    else:
        multiplier = float(behaviour.get("elevated_window_multiplier_above_48h", 2.0))
    return duration_h + multiplier * duration_h


def service_control_active(config: dict, day: int, hour_in_day: float) -> bool:
    """Gate for EVCAR's controlled partial-charging service action.

    This mirrors the operational response study partial-charging window semantics: a lag after
    outage onset and either an outage-only or elevated-window end. The cap
    level is chosen by the EVCAR service controller instead of a global scalar.
    """
    evcar_cfg = config.get("evcar") or {}
    if not bool(evcar_cfg.get("enabled", False)):
        return False
    service_cfg = evcar_cfg.get("service_control") or {}
    if not bool(service_cfg.get("enabled", True)):
        return False
    rel_h = outage_relative_hour(config, int(day), float(hour_in_day))
    if rel_h is None:
        return False
    outage_cfg = config.get("outage") or {}
    duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    if duration_h <= 0.0:
        return False
    start_h = float(service_cfg.get("awareness_lag_h", 1.0))
    window = str(service_cfg.get("active_window", "outage")).lower()
    if window == "outage":
        end_h = duration_h
    elif window == "elevated":
        end_h = elevated_window_end_h(config)
    else:
        raise ValueError(f"unknown EVCAR service active_window: {window}")
    return start_h <= float(rel_h) < end_h
