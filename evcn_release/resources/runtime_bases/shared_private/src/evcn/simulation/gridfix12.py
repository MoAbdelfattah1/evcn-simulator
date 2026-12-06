"""Recompute a queued request's charging power when service starts.

Public DC sessions use the per-model curves in evcn.charging.dc_curves.
The request carries service_power_rule inputs with kind dc_curve;
service_power_kw recomputes constant-equivalent power from the SoC at
admission and the remaining parking window, after pending idle depletion
has been debited. The selected target SoC is unchanged.

cv_tail_effective_power_kw retains the reference two-stage approximation
for direct comparisons. It uses nominal power up to the 80 % knee and
nominal power times cv_tail_power_frac above that knee; equivalent power
therefore depends on starting SoC. No engine path calls this reference
function. charging_parameters.realistic_cv_tail and cv_tail_power_frac are
listed in master.DOCUMENTED_UNUSED_KEYS.
"""
from __future__ import annotations

CV_TAIL_KNEE_SOC_PERCENT = 80.0


def cv_tail_effective_power_kw(power_kw: float, charge_efficiency: float, frac: float, soc0: float,
                               target_soc_percent: float, energy_needed_kwh: float, capacity_kwh: float) -> float:
    """Constant-equivalent grid power of a tapered DC session from soc0 to target_soc_percent (the engine's CV-tail rule,
    gridfix11 agent_day.py:4627-4636): below the knee at power_kw, above it at power_kw x frac. gridfix24: not called by
    the engine any more (kept as the record of the replaced rule)."""
    if target_soc_percent <= 80.0 or soc0 >= 80.0:
        return float(power_kw) if soc0 < 80.0 else float(power_kw) * frac
    kwh_to_80 = max(0.0, (80.0 - soc0) * float(capacity_kwh) / 100.0)
    kwh_after_80 = max(0.0, energy_needed_kwh - kwh_to_80)
    t_full = kwh_to_80 / max(1e-9, float(power_kw) * charge_efficiency)
    t_taper = kwh_after_80 / max(1e-9, float(power_kw) * frac * charge_efficiency)
    t_total = max(1e-9, t_full + t_taper)
    return (kwh_to_80 + kwh_after_80) / (t_total * charge_efficiency)


def service_plan(request, soc0: float, energy_needed_kwh: float, window_h: float | None = None):
    """From soc0 with energy_needed_kwh into the battery, within window_h (the remaining parking window, known at admission);
    None for a request without a rule (constant power).
    """
    rule = getattr(request, 'service_power_rule', None)
    if rule is None:
        return None
    if rule.get('kind') != 'dc_curve':
        raise ValueError(f"unknown service_power_rule {rule!r} (gridfix24: only the 'dc_curve' rule exists)")
    from evcn.charging.dc_curves import plan_dc_session
    return plan_dc_session(rule['vehicle_model'], float(rule['dc_power_cap_kw']), float(request.agent.battery_capacity_kwh),
                           float(soc0), float(energy_needed_kwh), float(request.efficiency), window_h=window_h)


def service_power_kw(request, soc0: float, energy_needed_kwh: float, window_h: float | None = None) -> float:
    """Grid power of `request` (a ChargeRequest) for a session from soc0 with energy_needed_kwh: gridfix24, the constant
    equivalent power of the DC curve within window_h when the request carries the curve rule (service_power_rule), else
    its constant power."""
    plan = service_plan(request, soc0, energy_needed_kwh, window_h)
    return float(request.power_kw) if plan is None else float(plan.grid_power_kw)
