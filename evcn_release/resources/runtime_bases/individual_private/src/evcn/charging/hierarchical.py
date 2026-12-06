from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from evcn.charging.fis_27rule import charging_probability_27rule
from evcn.charging.fis_6rule import charging_probability_6rule
from evcn.config import load_config, project_root, resolve_path

@dataclass(frozen=True)
class ChargingProfile:
    """Vehicle energy properties and private-charging access used by the decision hierarchy."""
    current_soc_percent: float
    battery_capacity_kwh: float
    energy_consumption_kwh_100km: float
    max_charge_power_ac_kw: int
    soc_floor_percent: float
    has_home_charging: bool
    has_work_charging: bool
    home_charging_trigger_soc_percent: float = 70.0

@dataclass(frozen=True)
class ChargingContext:
    """Current activity, travel requirements and outage information for one charging decision."""
    is_home_node: bool
    is_work_node: bool
    parking_duration_h: float
    normalized_public_cost: float
    nearest_public_station_id: int | None
    next_charging_opportunity_distance_km: float
    next_trip_distance_km: float
    next_trip_in_h: float
    outage_active: bool
    decision_random_draw: float
    phase: str = "phase2"
    # Optional behavioural-stress context (defaults match the off state).
    home_in_outage: bool = False
    outage_imminent_h: float | None = None
    post_outage_rebound_active: bool = False
    behaviour_cfg: dict | None = None

@lru_cache(maxsize=1)
def _charging_config() -> dict:
    return load_config(resolve_path("config/charging.yaml", project_root()))["charging"]

def make_hierarchical_charging_decision(
    profile: ChargingProfile,
    context: ChargingContext,
    charging_cfg: dict | None = None,
) -> dict:
    """Choose a charging action using the safety, home, workplace and public hierarchy.

    Evaluate the vehicle's SoC and travel requirements with its charging access
    and the current activity context. Return the decision dictionary used by the
    agent-day execution path.
    """
    cfg = charging_cfg or _charging_config()

    # L0 safety threshold uses the agent's class-specific SOC floor plus the
    # configured reserve margin and the energy required to reach the next
    # charging opportunity.
    required_soc_percent = (
        profile.soc_floor_percent
        + 100.0
        * (profile.energy_consumption_kwh_100km / 100.0)
        * context.next_charging_opportunity_distance_km
        / profile.battery_capacity_kwh
        + 100.0 * float(cfg["safety_margin_fraction_of_battery"])
    )
    # L0 also fires when the predicted SOC at the next destination would fall
    # below the safety_alpha complement (the unreserved fraction of battery).
    _safety_alpha = float(cfg.get("safety_alpha", 0.90))
    _dest_floor_pp = 100.0 * (1.0 - _safety_alpha)  # default 10 %
    _energy_to_dest_kwh = (
        (profile.energy_consumption_kwh_100km / 100.0)
        * float(getattr(context, "next_trip_distance_km", 0.0) or 0.0)
    )
    _predicted_soc_at_dest = profile.current_soc_percent - 100.0 * (
        _energy_to_dest_kwh / max(profile.battery_capacity_kwh, 1e-9)
    )
    _l0_destination_low = _predicted_soc_at_dest <= _dest_floor_pp
    if profile.current_soc_percent < required_soc_percent or _l0_destination_low:
        if context.nearest_public_station_id is None:
            return {"will_charge": False, "layer": "L0_stranded"}
        # safety_alpha < 1.0 caps the L0 top-up below 100 % SOC. The
        # EVCN_SAFETY_ALPHA env var takes precedence so a scenario can override
        # per-run without touching the cached YAML; workers spawned by master.py
        # inherit the value at fork/spawn time.
        if charging_cfg is None:
            import os as _os
            _env_alpha = _os.environ.get("EVCN_SAFETY_ALPHA")
            safety_alpha = float(_env_alpha) if _env_alpha else float(cfg.get("safety_alpha", 1.0))
        else:
            safety_alpha = float(cfg.get("safety_alpha", 1.0))
        return {
            "will_charge": True,
            "layer": "L0_safety",
            "alpha": safety_alpha,
            "charge_power_kw": None,
            "station_id": context.nearest_public_station_id,
        }

    # Behavioural-stress knobs (read once; empty dict when not active).
    _beh = context.behaviour_cfg or {}
    _panic_drop_pp = float(_beh.get("panic_home_trigger_drop_pp", 0.0)) if _beh else 0.0
    _hoard_amp    = float(_beh.get("hoarding_fis_amplifier", 1.0))     if _beh else 1.0
    _rebound_pp   = float(_beh.get("rebound_trigger_damping_pp", 0.0)) if _beh else 0.0
    # Effective trigger SOC for L1_home — panic lowers threshold (=more likely to charge),
    # rebound raises it (=less likely to charge, damping the post-outage surge).
    _trigger_eff = float(profile.home_charging_trigger_soc_percent)
    # Panic: announced outage in next few hours or outage already active → lower threshold
    if (context.outage_imminent_h is not None and float(context.outage_imminent_h) <= 4.0) or context.outage_active:
        _trigger_eff = _trigger_eff + _panic_drop_pp  # drop_pp is positive → lower threshold
    # Inside the post-outage rebound window agents charge MORE (higher trigger
    # SOC) — fear of a repeat outage drives the top-up. The legacy
    # `rebound_trigger_damping_pp` key is honoured as a fallback; the modern
    # `rebound_trigger_increase_pp` takes precedence and adds to the trigger.
    _rebound_increase_pp = float(_beh.get("rebound_trigger_increase_pp",
                                              -float(_beh.get("rebound_trigger_damping_pp", 0.0))))
    if context.post_outage_rebound_active and _rebound_increase_pp != 0.0:
        _trigger_eff = _trigger_eff + _rebound_increase_pp  # POSITIVE → easier to trigger

    # L1 home: trigger only when SOC is meaningfully low (below the agent's own trigger threshold).
    # Each agent draws their threshold from N(70%, sd=10%) at population generation time, capturing
    # realistic behavioral heterogeneity. An agent at 87% who drew trigger=70% will NOT charge.
    if (
        context.is_home_node
        and profile.has_home_charging
        and context.parking_duration_h >= float(cfg["home_min_parking_h"])
        and profile.current_soc_percent < _trigger_eff
    ):
        alpha = min(
            1.0,
            (float(cfg["home_target_soc_percent"]) - profile.current_soc_percent)
            / max(1e-9, 100.0 - profile.current_soc_percent),
        )
        return {
            "will_charge": True,
            "layer": "L1_home",
            "alpha": alpha,
            "charge_power_kw": float(cfg["home_charge_power_kw"]),
            "station_id": None,
        }

    if (
        context.is_work_node
        and profile.has_work_charging
        and context.parking_duration_h >= float(cfg["work_min_parking_h"])
        and profile.current_soc_percent < float(
            # Scenarios can override work_charging_trigger_soc_percent via
            # charging_parameters_override. Default 60 %.
            cfg.get("work_charging_trigger_soc_percent", 60.0)
        )
    ):
        alpha = min(
            1.0,
            (float(cfg["work_target_soc_percent"]) - profile.current_soc_percent)
            / max(1e-9, 100.0 - profile.current_soc_percent),
        )
        return {
            "will_charge": True,
            "layer": "L2_work",
            "alpha": alpha,
            "charge_power_kw": min(int(profile.max_charge_power_ac_kw), float(cfg["work_charge_power_kw"])),
            "station_id": None,
        }

    if context.nearest_public_station_id is None:
        return {
            "will_charge": False,
            "layer": "L3_skip",
            "charge_probability": 0.0,
            "skip_reason": "no_public_station",
        }

    # Voluntary L3 is a public top-up decision, not a reason to plug in at 80+
    # SOC. L0 safety above has already handled genuine range-risk cases.
    if context.outage_active or context.post_outage_rebound_active:
        public_trigger_soc = float(
            cfg.get(
                "outage_public_charging_trigger_soc_percent",
                cfg.get("fast_charger_target_soc_percent", 80.0),
            )
        )
    else:
        public_trigger_soc = float(
            cfg.get(
                "voluntary_public_charging_trigger_soc_percent",
                cfg.get("fast_charger_target_soc_percent", 80.0),
            )
        )
    min_deficit_pp = max(0.0, float(cfg.get("voluntary_public_min_soc_deficit_percent", 0.0)))
    public_target_soc = float(cfg.get("fast_charger_target_soc_percent", 80.0))
    max_public_soc = min(public_trigger_soc, public_target_soc - min_deficit_pp)
    if profile.current_soc_percent >= max_public_soc:
        return {
            "will_charge": False,
            "layer": "L3_skip",
            "charge_probability": 0.0,
            "skip_reason": "public_soc_above_trigger",
            "public_soc_trigger_percent": float(max_public_soc),
        }

    if context.phase == "phase0":
        charge_probability = charging_probability_6rule(
            residual_soc_fraction=profile.current_soc_percent / 100.0,
            arrival_soc_fraction=profile.current_soc_percent / 100.0,
        )
    else:
        charge_probability = charging_probability_27rule(
            soc_fraction=profile.current_soc_percent / 100.0,
            parking_duration_h=context.parking_duration_h,
            normalized_cost=context.normalized_public_cost,
        )
    # Hoarding behaviour: during an outage, agents whose home district (or
    # current district) is blacked out are more likely to top up at a public
    # station when one is available. Multiply the FIS probability, cap at 1.0.
    if context.outage_active and context.home_in_outage and _hoard_amp > 1.0:
        charge_probability = min(1.0, charge_probability * _hoard_amp)

    one_trip_reserve_percent = (
        100.0
        * (profile.energy_consumption_kwh_100km / 100.0)
        * context.next_trip_distance_km
        / profile.battery_capacity_kwh
    )
    # disable_l3b_wait: when True, the L3b "voluntarily defer because the next
    # trip is short and price is high" branch is bypassed during outage. Field
    # evidence shows that real users panic-charge instead of deferring, so the
    # default L3b logic understates the outage QoS impact.
    _disable_l3b = bool(_beh.get("disable_l3b_wait", False)) if _beh else False
    if (
        not _disable_l3b
        and context.outage_active
        and charge_probability < float(cfg["l3b_probability_threshold"])
        and profile.current_soc_percent > profile.soc_floor_percent + one_trip_reserve_percent
        and context.next_trip_in_h <= float(cfg["l3b_next_trip_threshold_h"])
    ):
        return {
            "will_charge": False,
            "layer": "L3b_wait",
            "charge_probability": charge_probability,
        }

    if context.decision_random_draw < charge_probability:
        return {
            "will_charge": True,
            "layer": "L3_public",
            "alpha": 1.0,
            "charge_power_kw": None,
            "station_id": context.nearest_public_station_id,
            "charge_probability": charge_probability,
        }
    return {
        "will_charge": False,
        "layer": "L3_skip",
        "charge_probability": charge_probability,
    }
