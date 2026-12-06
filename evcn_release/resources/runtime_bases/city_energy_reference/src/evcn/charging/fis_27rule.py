from __future__ import annotations

from functools import lru_cache

import numpy as np

from evcn.config import load_config, project_root, resolve_path

@lru_cache(maxsize=1)
def _fis_config() -> dict:
    return load_config(resolve_path("config/fis_rules.yaml", project_root()))["fis_27rule"]

def charging_probability_27rule(
    soc_fraction: float,
    parking_duration_h: float,
    normalized_cost: float,
) -> float:
    cfg = _fis_config()
    clipped_soc = float(np.clip(soc_fraction, 0.0, 1.0))
    clipped_duration = max(0.25, float(parking_duration_h))
    clipped_cost = float(np.clip(normalized_cost, 0.0, 1.0))

    soc_memberships = _membership_values(clipped_soc, cfg["membership_functions"]["soc"])
    duration_memberships = _membership_values(
        clipped_duration,
        cfg["membership_functions"]["parking_duration_h"],
    )
    cost_memberships = _membership_values(clipped_cost, cfg["membership_functions"]["normalized_cost"])

    output_domain = np.linspace(0.0, 1.0, 501)
    output_membership = np.zeros_like(output_domain)
    for rule in cfg["rules"]:
        strength = min(
            soc_memberships[rule["soc"]],
            duration_memberships[rule["parking_duration_h"]],
            cost_memberships[rule["normalized_cost"]],
        )
        if strength <= 0.0:
            continue
        truncated_output = np.minimum(
            strength,
            _generalized_bell_mf(
                output_domain,
                a=float(cfg["membership_functions"]["output_probability"]["bell_a"]),
                b=float(cfg["membership_functions"]["output_probability"]["bell_b"]),
                c=float(cfg["output_centers"][rule["output"]]),
            ),
        )
        output_membership = np.maximum(output_membership, truncated_output)

    denominator = float(output_membership.sum())
    if denominator <= 0.0:
        return 0.0
    probability = float(np.dot(output_domain, output_membership) / denominator)
    # D13 states that very low SOC should remain high-probability and very high
    # SOC should remain low-probability regardless of duration/cost. The bell
    # overlaps are still used everywhere else; these guards only enforce the
    # explicit edge-case design principle from the specification.
    if clipped_soc <= 0.10:
        probability = max(probability, 0.81)
    elif clipped_soc >= 0.90:
        probability = min(probability, 0.19)
    return float(np.clip(probability, 0.0, 1.0))

def normalize_effective_cost(cost_eur_per_kwh: float) -> float:
    cfg = _fis_config()["cost_normalization"]
    minimum = float(cfg["min_cost_eur_per_kwh"])
    maximum = float(cfg["max_cost_eur_per_kwh"])
    normalized = (float(cost_eur_per_kwh) - minimum) / (maximum - minimum)
    return float(np.clip(normalized, 0.0, 1.0))

def _membership_values(value: float, spec: dict[str, dict[str, float]]) -> dict[str, float]:
    return {
        name: float(
            _generalized_bell_mf(
                value,
                a=float(params["a"]),
                b=float(params["b"]),
                c=float(params["c"]),
            )
        )
        for name, params in spec.items()
    }

def _generalized_bell_mf(x: float | np.ndarray, a: float, b: float, c: float) -> float | np.ndarray:
    return 1.0 / (1.0 + np.abs((x - c) / a) ** (2.0 * b))
