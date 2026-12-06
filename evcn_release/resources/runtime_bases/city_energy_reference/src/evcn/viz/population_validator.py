"""Population CSV validator.

The engine consumes a population cache produced by `generate_population()` —
see `src/evcn/agents/population.py::EVAgent`. Users who bring their own data
need to satisfy the same column schema and value ranges; this module enforces
that and surfaces clean errors instead of letting the engine crash deep
inside numpy.

Public surface:
    REQUIRED_COLUMNS  - list of column names that MUST be present
    OPTIONAL_COLUMNS  - additional columns the engine accepts but doesn't require
    validate(df, *, allowed_districts) -> ValidationResult
    example_dataframe(n=10) -> pandas.DataFrame
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

import pandas as pd

REQUIRED_COLUMNS: list[str] = [
    "agent_id",
    "occupation",
    "has_job",
    "vehicle_class",
    "vehicle_model",
    "soc_floor_percent",
    "battery_capacity_kwh",
    "energy_consumption_kwh_100km",
    "max_charge_power_dc_kw",
    "max_charge_power_ac_kw",
    "home_node",
    "home_district",
    "work_node",
    "work_district",
    "shop_node",
    "shop_district",
    "has_home_charging",
    "has_work_charging",
    "initial_soc",
]

OPTIONAL_COLUMNS: list[str] = [
    "home_charging_trigger_soc_percent",
]

ALLOWED_OCCUPATIONS: set[str] = {
    "full-time", "part-time", "full_time", "part_time", "unemployed", "retired", "student", "non_worker",
}
ALLOWED_VEHICLE_CLASSES: set[str] = {"small", "medium", "large"}


@dataclass
class ValidationResult:
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": self.errors,
            "warnings": self.warnings,
            "summary": self.summary,
        }


def validate(
    df: pd.DataFrame,
    *,
    allowed_districts: Optional[Iterable[int]] = None,
    strict_occupations: bool = False,
    strict_vehicle_classes: bool = False,
) -> ValidationResult:
    """Check that `df` is a usable population cache.

    `allowed_districts` defaults to None, which skips the district sanity
    check. Pass {1..6} for the default network.
    """
    res = ValidationResult()
    n = len(df)
    res.summary["n_rows"] = int(n)

    # 1) required columns present
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        res.errors.append(f"missing required columns: {missing}")
        res.ok = False
        return res  # nothing else makes sense to check

    # 2) row count sanity
    if n == 0:
        res.errors.append("CSV is empty (0 rows).")
        res.ok = False
        return res
    if n < 3500:
        res.warnings.append(
            f"only {n} rows — below the smoke-mode minimum (3500). "
            "Set `allow_small_sample: true` in your scenario or use "
            "`run_mode: smoke` to enable smoke-mode."
        )

    # 3) agent_id uniqueness + integer
    if not pd.api.types.is_integer_dtype(df["agent_id"]):
        res.errors.append("agent_id must be an integer column.")
        res.ok = False
    elif df["agent_id"].duplicated().any():
        dups = int(df["agent_id"].duplicated().sum())
        res.errors.append(f"agent_id has {dups} duplicate value(s); must be unique.")
        res.ok = False

    # 4) initial_soc range
    soc = pd.to_numeric(df["initial_soc"], errors="coerce")
    if soc.isna().any():
        res.errors.append(
            f"{int(soc.isna().sum())} rows have non-numeric initial_soc."
        )
        res.ok = False
    else:
        if (soc < 0).any() or (soc > 100).any():
            res.errors.append(
                "initial_soc must be in [0, 100] (interpreted as percent)."
            )
            res.ok = False
        if (soc < 5).mean() > 0.10:
            res.warnings.append(
                f">{(soc < 5).mean():.0%} of agents start below 5% SOC — "
                "the simulation will likely strand many agents on day 1."
            )

    # 5) occupation values
    occ = df["occupation"].astype(str)
    bad_occ = set(occ.unique()) - ALLOWED_OCCUPATIONS
    if bad_occ:
        msg = f"occupation has unknown labels: {sorted(bad_occ)}"
        if strict_occupations:
            res.errors.append(msg + f". Allowed: {sorted(ALLOWED_OCCUPATIONS)}.")
            res.ok = False
        else:
            res.warnings.append(msg)

    # 6) vehicle_class values
    vc = df["vehicle_class"].astype(str)
    bad_vc = set(vc.unique()) - ALLOWED_VEHICLE_CLASSES
    if bad_vc:
        msg = f"vehicle_class has unknown labels: {sorted(bad_vc)}"
        if strict_vehicle_classes:
            res.errors.append(
                msg + f". Allowed: {sorted(ALLOWED_VEHICLE_CLASSES)}."
            )
            res.ok = False
        else:
            res.warnings.append(msg)

    # 7) battery + consumption ranges
    bcap = pd.to_numeric(df["battery_capacity_kwh"], errors="coerce")
    if bcap.isna().any() or (bcap <= 0).any() or (bcap > 250).any():
        res.errors.append(
            "battery_capacity_kwh must be a positive number in (0, 250] kWh."
        )
        res.ok = False
    cons = pd.to_numeric(df["energy_consumption_kwh_100km"], errors="coerce")
    if cons.isna().any() or (cons <= 0).any() or (cons > 60).any():
        res.errors.append(
            "energy_consumption_kwh_100km must be in (0, 60] kWh/100km."
        )
        res.ok = False

    # 8) charge powers
    dc = pd.to_numeric(df["max_charge_power_dc_kw"], errors="coerce")
    ac = pd.to_numeric(df["max_charge_power_ac_kw"], errors="coerce")
    if dc.isna().any() or (dc < 0).any() or (dc > 400).any():
        res.errors.append(
            "max_charge_power_dc_kw must be in [0, 400] kW."
        )
        res.ok = False
    if ac.isna().any() or (ac < 0).any() or (ac > 50).any():
        res.errors.append(
            "max_charge_power_ac_kw must be in [0, 50] kW."
        )
        res.ok = False

    # 9) districts in allowed set
    if allowed_districts is not None:
        allowed = set(int(d) for d in allowed_districts)
        for col in ("home_district", "shop_district"):
            bad = set(df[col].dropna().astype(int).unique()) - allowed
            if bad:
                res.errors.append(
                    f"{col} contains district id(s) {sorted(bad)} not in the "
                    f"active network {sorted(allowed)}."
                )
                res.ok = False
        wd = df["work_district"].dropna().astype(int).unique()
        bad_wd = set(int(x) for x in wd) - allowed
        if bad_wd:
            res.errors.append(
                f"work_district contains id(s) {sorted(bad_wd)} not in the "
                f"active network {sorted(allowed)}."
            )
            res.ok = False

    # 10) booleans
    for col in ("has_home_charging", "has_work_charging", "has_job"):
        # accept python bools, 0/1, or 'True'/'False' strings — coerce gently
        try:
            _ = df[col].astype(bool)
        except Exception:
            res.errors.append(f"{col} must be coercible to bool.")
            res.ok = False

    # 11) summary stats
    if res.ok:
        res.summary.update({
            "occupation_mix": occ.value_counts(normalize=True).round(3).to_dict(),
            "vehicle_mix":   vc.value_counts(normalize=True).round(3).to_dict(),
            "mean_initial_soc": float(soc.mean()),
            "mean_battery_kwh": float(bcap.mean()),
            "home_charging_share": float(df["has_home_charging"].astype(bool).mean()),
        })
    return res


def example_dataframe(n: int = 10) -> pd.DataFrame:
    """Build a minimal valid example. Useful for the `/api/population/example.csv`
    download endpoint and as documentation by example.
    """
    import numpy as np

    rng = np.random.default_rng(42)
    occupations = rng.choice(
        ["full_time", "part_time", "unemployed"], size=n, p=[0.75, 0.20, 0.05],
    )
    vehicle_classes = rng.choice(
        ["small", "medium", "large"], size=n, p=[0.25, 0.55, 0.20],
    )
    rows = []
    for i in range(n):
        occ = str(occupations[i])
        vc = str(vehicle_classes[i])
        battery = {"small": 40.0, "medium": 60.0, "large": 90.0}[vc]
        cons = {"small": 14.0, "medium": 17.0, "large": 21.0}[vc]
        max_dc = {"small": 100, "medium": 150, "large": 270}[vc]
        rows.append({
            "agent_id": i + 1,
            "occupation": occ,
            "has_job": occ != "unemployed",
            "vehicle_class": vc,
            "vehicle_model": f"{vc}_default",
            "soc_floor_percent": 10,
            "battery_capacity_kwh": battery,
            "energy_consumption_kwh_100km": cons,
            "max_charge_power_dc_kw": max_dc,
            "max_charge_power_ac_kw": 11,
            "home_node": int(rng.integers(1, 24)),
            "home_district": int(rng.choice([1, 4, 6])),
            "work_node": int(rng.integers(1, 24)) if occ != "unemployed" else None,
            "work_district": int(rng.choice([2, 3, 5])) if occ != "unemployed" else None,
            "shop_node": int(rng.integers(1, 24)),
            "shop_district": int(rng.choice([1, 2, 3, 4, 5, 6])),
            "has_home_charging": bool(rng.random() < 0.62),
            "has_work_charging": bool(occ != "unemployed" and rng.random() < 0.18),
            "initial_soc": float(min(100.0, max(20.0, rng.normal(70, 12)))),
            "home_charging_trigger_soc_percent":
                float(min(90.0, max(40.0, rng.normal(70, 8)))),
        })
    return pd.DataFrame(rows)
