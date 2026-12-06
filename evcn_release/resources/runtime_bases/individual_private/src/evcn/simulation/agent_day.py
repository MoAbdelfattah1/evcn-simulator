from __future__ import annotations
import math

from collections import defaultdict
import hashlib

import networkx as nx
import numpy as np

from evcn.agents.ev_agent import EVAgentState
from evcn.agents.trip_chain import (
    apply_outage_travel_behaviour,
    inject_night_activity,
    sample_chain_type,
    sample_parking_duration,
    sample_start_time,
    sample_trip_count,
)
from evcn.charging.fis_6rule import charging_probability_6rule
from evcn.charging.hierarchical import ChargingContext, ChargingProfile, make_hierarchical_charging_decision
from evcn.charging.station_selection import select_station_normal, select_station_outage
from evcn.queuing.station_queue import StationQueue
from evcn.simulation.optional_control import (
    build_recovery_decision,
    decorate_payload_with_recovery,
    is_evcar_enabled,
    redistribution_applies_after_failure,
    redistribution_applies_before_station_search,
    service_alpha,
    update_service_for_district,
)
from evcn.simulation.outage import outage_districts_at, available_service_window
from evcn.simulation import outage_response as _outage_response
from evcn.case_studies.road_context import get_access, select_site
from evcn.simulation.causal_events import pause_at, ChargeRequest, DriveRequest, drain_legacy

_EMERGENCY_NIGHT_RNG_SALT = 0x5EED5AFE


def _lookup_symmetric(
    lookup: dict[tuple[int, int], float] | None,
    origin_node: int,
    destination_node: int,
) -> float | None:
    if lookup is None:
        return None
    value = lookup.get((int(origin_node), int(destination_node)))
    if value is None:
        value = lookup.get((int(destination_node), int(origin_node)))
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if np.isfinite(out) else None


def _stable_uniform_h(key_parts: tuple, low_h: float, high_h: float) -> float:
    low = float(low_h)
    high = float(high_h)
    if high <= low:
        return max(0.0, low)
    raw = "|".join(str(part) for part in key_parts).encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    unit = int.from_bytes(digest[:8], "big") / float(2**64 - 1)
    return low + (high - low) * unit


def _empty_reroute_fields(
    original_station: dict | None,
    final_station: dict | None,
) -> dict:
    return {
        "original_station_id": None if original_station is None else int(original_station["station_id"]),
        "original_node": None if original_station is None else int(original_station["node"]),
        "original_station_district": None if original_station is None else int(original_station["district_id"]),
        "final_station_id": None if final_station is None else int(final_station["station_id"]),
        "final_node": None if final_station is None else int(final_station["node"]),
        "final_station_district": None if final_station is None else int(final_station["district_id"]),
        "reroute_tier": 0,
        "reroute_distance_km": 0.0,
        "reroute_travel_time_h": 0.0,
        "same_node_station_transfer_time_h": 0.0,
        "physical_reroute_h": 0.0,
        "reroute_soc_drain_percent": 0.0,
        "reroute_energy_kwh": 0.0,
        "reroute_distance_imputed": False,
        "reroute_rejected_reason": "",
    }


def _physical_reroute_fields(
    *,
    agent_id: int,
    day: int,
    original_station: dict | None,
    final_station: dict | None,
    charging_cfg: dict,
    distance_lookup: dict[tuple[int, int], float] | None,
    travel_time_lookup: dict[tuple[int, int], float] | None,
    current_soc_percent: float,
    battery_capacity_kwh: float,
    consumption_kwh_per_km: float,
    depleted_tow_available: bool = False,
) -> tuple[dict, str | None]:
    fields = _empty_reroute_fields(original_station, final_station)
    if original_station is None or final_station is None:
        return fields, None
    original_station_id = int(original_station["station_id"])
    final_station_id = int(final_station["station_id"])
    exact_access = get_access(charging_cfg)
    exact_route = None
    if exact_access is not None:
        origin = original_station.get("_access_origin")
        exact_route = (exact_access.route_to_station(origin[0], origin[1], final_station_id)
                       if origin else exact_access.route_between_sites(original_station_id, final_station_id))
    if original_station_id == final_station_id and exact_route is None:
        return fields, None

    original_node = int(original_station["node"])
    final_node = int(final_station["node"])
    fields["final_station_id"] = final_station_id
    fields["final_node"] = final_node
    fields["final_station_district"] = int(final_station["district_id"])

    if original_node == final_node and exact_route is None:
        transfer_h = _stable_uniform_h(
            (
                int(agent_id),
                int(day),
                original_station_id,
                final_station_id,
            ),
            float(charging_cfg.get("same_node_station_transfer_min_h", 8.0 / 60.0)),
            float(charging_cfg.get("same_node_station_transfer_max_h", 12.0 / 60.0)),
        )
        fields.update(
            {
                "reroute_tier": 2,
                "same_node_station_transfer_time_h": float(transfer_h),
                "physical_reroute_h": float(transfer_h),
            }
        )
        return fields, None

    distance_km = exact_route.distance_km if exact_route is not None else _lookup_symmetric(distance_lookup, original_node, final_node)
    travel_time_h = exact_route.travel_time_h if exact_route is not None else _lookup_symmetric(travel_time_lookup, original_node, final_node)
    if distance_km is None or travel_time_h is None or not math.isfinite(distance_km) or not math.isfinite(travel_time_h):
        fields["reroute_rejected_reason"] = "reroute_lookup_missing"
        return fields, "reroute_lookup_missing"

    distance_km = max(0.0, float(distance_km))
    travel_time_h = max(0.0, float(travel_time_h))
    reroute_energy_kwh = distance_km * max(1e-9, float(consumption_kwh_per_km))
    drain_percent = 100.0 * reroute_energy_kwh / max(1e-9, float(battery_capacity_kwh))
    stranded_floor = float(charging_cfg.get("stranded_soc_floor_percent", 5.0))
    # a car already at or below the floor cannot power any reroute, so this check deferred it for good (the lock
    # again, when its first charger was busy). Where the chronological physical-access tow exists (dev9-G2 access leg,
    # dev16 depleted tow), the reroute is allowed: the car drives until empty and is towed the rest of the way.
    if (float(current_soc_percent) - float(drain_percent) < stranded_floor - 1e-9
            and not (depleted_tow_available and float(current_soc_percent) <= stranded_floor + 1e-9)):
        fields.update(
            {
                "reroute_tier": 3,
                "reroute_distance_km": float(distance_km),
                "reroute_travel_time_h": float(travel_time_h),
                "physical_reroute_h": float(travel_time_h),
                "reroute_soc_drain_percent": float(drain_percent),
                "reroute_energy_kwh": float(reroute_energy_kwh),
                "reroute_rejected_reason": "reroute_drained_unreachable",
            }
        )
        return fields, "reroute_drained_unreachable"

    fields.update(
        {
            "reroute_tier": 3,
            "reroute_distance_km": float(distance_km),
            "reroute_travel_time_h": float(travel_time_h),
            "physical_reroute_h": float(travel_time_h),
            "reroute_soc_drain_percent": float(drain_percent),
            "reroute_energy_kwh": float(reroute_energy_kwh),
        }
    )
    return fields, None


def _emergency_night_rng(scenario_config: dict, day: int, agent_id: int) -> np.random.Generator:
    master_seed = int(scenario_config.get("seed", 0))
    key = (
        master_seed * 1_000_003
        + int(day) * 97_409
        + int(agent_id) * 65_537
        + _EMERGENCY_NIGHT_RNG_SALT
    ) & 0xFFFFFFFF
    return np.random.default_rng(key)


def _dev15_at_planned_origin(position, stop):
    """True when the car stands at the planned origin activity, not at a charger or elsewhere."""
    if str(position.get('label')) == 'public_station':
        return False
    if int(position.get('node', -1)) != int(stop['node']):
        return False
    px, py, sx, sy = position.get('x'), position.get('y'), stop.get('x'), stop.get('y')
    if px is None or sx is None:
        return px is None and sx is None
    return abs(float(px) - float(sx)) < 1.0 and abs(float(py) - float(sy)) < 1.0


def _causal_tow(scenario_config, agent, day, remaining_km, remaining_h, origin, dest_node, dest_district,
                dest_label, route_id, reason, route_fraction_start=0.0):
    """Move a battery-depleted vehicle along the remaining route by roadside recovery.

    The movement is recorded as recovery_tow and in vehicle_recoveries.csv.
    Towing does not credit battery energy. Returns the absolute recovery end time.
    """
    from evcn.simulation.causal_events import WaitUntil
    runtime=scenario_config['_causal_runtime'];horizon=float(scenario_config['_causal_horizon_h'])
    start=float(runtime.now);end=min(horizon,start+max(0.,float(remaining_h)))
    if end>start+1e-12:
        yield WaitUntil(end)
    end=float(runtime.now);offset=(int(day)-1)*24.
    if end>start+1e-12 or float(remaining_km)>0.:
        share=1. if float(remaining_h)<=0. else min(1.,(end-start)/float(remaining_h))
        ev={'agent_id':int(agent.agent_id),'day':int(day),'origin_node':int(origin['node']),'origin_district':int(origin['district']),
            'destination_node':int(dest_node),'destination_district':int(dest_district),'origin_label':'immobilised_roadside',
            'destination_label':str(dest_label),'distance_km':float(remaining_km)*share,'route_id':route_id,
            'soc_start_percent':float(agent.current_soc_percent),'reason':'recovery_tow','start_time_h':start-offset,
            'end_time_h':end-offset,'absolute_start_h':start,'absolute_end_h':end,'energy_kwh':0.0,'travel_time_h':end-start,
            'route_fraction_start':float(route_fraction_start),  # the tow starts where the car stopped on this route
            'route_fraction_end':1.0,'planned_arrival_absolute_h':start+max(0.,float(remaining_h)),'movement_outcome':'recovery_tow',
            'soc_end_percent':float(agent.current_soc_percent)}
        runtime.movements.append(ev);runtime.movements_by_agent_day[(int(agent.agent_id),int(day))].append(ev)
    runtime.recovery_events.append({'agent_id':int(agent.agent_id),'day_ended':int(day),'absolute_time_h':end,
        'from_label':'immobilised_roadside','from_node':int(origin['node']),'from_district':int(origin['district']),'from_x':origin.get('x'),'from_y':origin.get('y'),
        'to_label':str(dest_label),'to_node':int(dest_node),'to_district':int(dest_district),'to_x':None,'to_y':None,
        'soc_percent':float(agent.current_soc_percent),'reason':reason,'energy_credited_kwh':0.0})
    return end


def _dev39_recovery_charge(scenario_config, agent, day, node, district, charging_events, trace):
    """Switch, default off: a battery-depleted vehicle towed to its destination or plan start receives a roadside
    recovery charge up to charging_parameters.recovery_charge_target_soc_percent (mobile charger, no grid load). Without the
    switch a towed car arrives empty and, at stops where it cannot charge (outside Berlin), is towed again on every leg.
    Recorded as a charging event (location_kind 'recovery') for the energy balance, as a battery adjustment for the
    per-step state, and as energy_credited_kwh on the recovery row.
    """
    target = (scenario_config.get("charging_parameters") or {}).get("recovery_charge_target_soc_percent")
    if target is None:
        return 0.0
    soc0 = float(agent.current_soc_percent); target = float(target)
    if soc0 >= target - 1e-9:
        return 0.0
    kwh = (target - soc0) / 100.0 * float(agent.battery_capacity_kwh)
    runtime = scenario_config['_causal_runtime']; now = float(runtime.now); t = now - (int(day) - 1) * 24.0
    agent.current_soc_percent = target
    charging_events.append({"agent_id": int(agent.agent_id), "day": int(day), "district_id": int(district), "station_id": None,
        "node": int(node), "start_time_h": t, "end_time_h": t, "energy_kwh": float(kwh), "power_kw": 0.0, "grid_power_kw": 0.0,
        "location_kind": "recovery", "layer": "recovery_roadside", "tariff_eur_per_kwh": 0.0, "service_start_time_h": t,
        "requested_start_time_h": t, "queue_wait_h": 0.0, "available_charge_window_h": 0.0, "target_soc_percent": target,
        "energy_needed_kwh": float(kwh), "soc_before_charge_percent": soc0, "soc_after_charge_percent": target})
    trace["charged_energy_kwh"] += float(kwh)
    runtime.battery_adjustments.append({'agent_id': int(agent.agent_id), 'day': int(day), 'absolute_time_h': now,
        'reason': 'recovery_roadside_charge', 'soc_before_percent': soc0, 'soc_after_percent': target,
        'energy_removed_kwh': -float(kwh), 'idle_depletion_pp': 0.0})
    if runtime.recovery_events:
        runtime.recovery_events[-1]['energy_credited_kwh'] = float(kwh)
    return float(kwh)


def process_agent_day(*args, **kwargs):
    """Legacy reference entry point; causal runs use the same policy continuation."""
    return drain_legacy(process_agent_day_steps(*args, **kwargs))


def process_agent_day_steps(
    agent: EVAgentState,
    day: int,
    day_type: str,
    graph: nx.DiGraph,
    distance_lookup: dict[tuple[int, int], float],
    travel_time_lookup: dict[tuple[int, int], float],
    station_inventory_by_node: dict[int, list[dict]],
    node_queue_view: dict[int, StationQueue],
    station_queues: dict[int, StationQueue],
    station_end_times: dict[int, list[float]],
    scenario_config: dict,
    rng: np.random.Generator,
) -> dict:
    causal = bool(scenario_config.get("_causal_enabled"))
    # 'free' = the published engine's abstraction (charging at a chosen station costs no
    # access drive; the car stays at its activity; no outgoing/terminal station legs). 'physical' = dev9.
    _free_access_day = causal and str((scenario_config.get('charging_parameters') or {}).get('causal_access_mode','physical')).lower()=='free'
    if _free_access_day and get_access(scenario_config.get('charging_parameters') or {}) is not None:
        raise ValueError("causal_access_mode='free' is the RBTS abstraction of the published engine; Berlin (exact road access) uses 'physical'")  
    charging_policy = scenario_config["charging_policy"]
    phase = str(charging_policy.get("phase", "phase2"))
    hierarchy_enabled = bool(charging_policy.get("hierarchy_enabled", True))
    partial_charge_alpha = float(charging_policy.get("partial_charge_alpha", 1.0))
    charging_cfg = scenario_config["charging_parameters"]
    time_step_minutes = int(scenario_config.get("simulation", {}).get("time_step_minutes", 30))
    emit_timestep_states = bool(
        scenario_config.get("observability", {}).get("emit_agent_timestep_states", False)
    )
    # idle depletion. Default 0.0 (backward-compat). Realistic: 0.05-0.10 %/h.
    idle_depletion_pct_per_h = float(charging_cfg.get("idle_depletion_percent_per_hour", 0.0))

    start_soc_percent = float(agent.current_soc_percent)
    _trip_chain_cfg = scenario_config.get("trip_chain", {}) or {}
    planned_stops = _population_daily_plan_stops(agent, scenario_config)
    using_population_daily_plan = planned_stops is not None
    if using_population_daily_plan:
        stops = planned_stops
        current_time_h = float(stops[0].get("departure_time_h", 0.0) or 0.0)
        num_trips = max(0, len(stops) - 1)
        chain_type = _stops_to_chain_type(stops)
    else:
        current_time_h = float(sample_start_time(agent.occupation, day_type, rng=rng))
        # dev38-W1 (MiD 2023, Table B P34.3: work activity on 14 % of Saturdays and 9 % of Sundays against
        # 73 % of weekdays): the RBTS chain tables ignore the day type, so 91 % of agents "worked" on the simulated weekend.
        # With trip_chain.weekend_work_probability = {saturday: p, sunday: q}, a full- or part-time worker keeps a work chain on
        # that day with probability p (q); otherwise the day's trip count and chain come from the non-work table. The draw is a
        # stable hash of (agent, day), so the random stream and every weekday are unchanged. Stays keep the person's own
        # weekend parameters. No effect on Berlin (population daily plans) or when the key is absent.
        _chain_occ = agent.occupation
        _wwp = _trip_chain_cfg.get("weekend_work_probability")
        if (isinstance(_wwp, dict) and day_type in ("saturday", "sunday")
                and str(agent.occupation) in ("full-time", "part-time")):
            if _stable_uniform_h((int(agent.agent_id), int(day), "weekend_work"), 0.0, 1.0) >= float(_wwp.get(day_type, 1.0)):
                _chain_occ = "unemployed"
        num_trips = sample_trip_count(_chain_occ, day_type=day_type, rng=rng)
        # optional D5 traffic boost via O-chain probability multiplier.
        _o_chain_mult = float(_trip_chain_cfg.get("o_chain_probability_multiplier", 1.0))
        chain_type = sample_chain_type(
            _chain_occ, num_trips, day_type=day_type, rng=rng,
            o_chain_probability_multiplier=_o_chain_mult,
        )

    # night activity floor for non-workers (scenario-configurable).
    _night_cfg = scenario_config.get("night_activity") or {}
    if _night_cfg and not using_population_daily_plan:
        chain_type, current_time_h = inject_night_activity(
            chain_type=chain_type,
            occupation=str(agent.occupation),
            current_start_time_h=float(current_time_h),
            rng=rng,
            night_cfg=_night_cfg,
        )

    # emergency overnight HO-OH trip during the elevated
    # outage window for low-SoC agents. Models the real-world urgency where
    # a desperate-to-charge driver will use an unusual hour. Without this,
    # the simulator produces UF≈0 every night during the elevated window
    # because nobody is on the road. Configured via outage_behaviour.emergency_night_charging.
    _enc_cfg = (scenario_config.get("outage_behaviour") or {}).get("emergency_night_charging") or {}
    
    if (_enc_cfg and not using_population_daily_plan and scenario_config["outage"].get("enabled", False)
            and is_in_elevated_window(scenario_config, int(day), 0.0)
            and _outage_behaviour_applies(scenario_config)):  # dev40-B1 gate (always True under the published uniform model)
        try:
            from evcn.agents.trip_chain import inject_emergency_night_charging
            _in_elev = is_in_elevated_window(scenario_config, int(day), float(current_time_h))
            chain_type, current_time_h, _ = inject_emergency_night_charging(
                chain_type=chain_type,
                current_start_time_h=float(current_time_h),
                current_soc_percent=float(agent.current_soc_percent),
                has_home_charging=bool(agent.has_home_charging),
                in_elevated_window=bool(_in_elev),
                rng=_emergency_night_rng(scenario_config, int(day), int(agent.agent_id)),
                cfg=_enc_cfg,
                sampled_time_allowed=lambda sampled_h: is_in_elevated_window(
                    scenario_config, int(day), float(sampled_h)
                ),
            )
        except Exception:
            pass

    # travel-behaviour change during outage. Active only if scenario declares
    # `outage_behaviour` block AND an outage is active at day-start for any district.
    # We check at day-start (current_time_h) because that is when the agent learns of
    # the outage for unannounced events (awareness_lead_h=0). For announced events,
    # an extended time window check would be plumbed via outage_config.awareness_lead_h
    # The default is zero; this setting is not read by the current branch.
    outage_behaviour_cfg = scenario_config.get("outage_behaviour") or {}
    if not causal and outage_behaviour_cfg and not using_population_daily_plan and scenario_config["outage"].get("enabled", False):
        day_start_outage = sorted(_trip_adaptation_outage_districts(
            scenario_config=scenario_config,
            day=int(day),
            hour_in_day=float(current_time_h),
        ))
        if day_start_outage:
            chain_type = apply_outage_travel_behaviour(
                chain_type=chain_type,
                occupation=str(agent.occupation),
                work_district=None if agent.work_district is None else int(agent.work_district),
                home_district=int(agent.home_district),
                outage_districts=set(day_start_outage),
                outage_behaviour_cfg=outage_behaviour_cfg,
                rng=rng,
            )
    # substitute-destination redirect. The "O*" marker
    # set by trip_chain.apply_outage_travel_behaviour signals the O stop
    # should be redirected to a NON-outage district.
    resampled_o = "O*" in chain_type
    if resampled_o and not using_population_daily_plan:
        chain_type = chain_type.replace("O*", "O")
        outage_districts_set = set()
        outage_cfg2 = scenario_config.get("outage") or {}
        if outage_cfg2.get("enabled", False):
            outage_districts_set = set(int(d) for d in outage_cfg2.get("outage_districts", []))
        if outage_districts_set:
            non_outage_districts = [d for d in [1, 2, 3, 4, 5, 6] if d not in outage_districts_set]
            if non_outage_districts:
                chosen = int(rng.choice(non_outage_districts))
                # Override the agent's shop_district so node_for_label("O")
                # picks a node in the chosen non-outage district. This is
                # transient — only applies to this day's chain.
                agent.shop_district = chosen
    if not using_population_daily_plan:
        stops = _labels_to_stop_dicts(_chain_to_stops(chain_type), agent)

    # pre-trip distance-aware trigger adjustment.
    # Sum the planned daily distance from the (chain → stops) sequence using the
    # already-built `distance_lookup`. Bump the agent's effective home-charging
    # trigger by `extra_pp_per_km × max(0, expected_km - threshold_km)` when the
    # day's distance is unusually long so long-day agents charge more proactively.
    # .
    _pretrip_cfg = scenario_config.get("pretrip_distance_aware") or {}
    if bool(_pretrip_cfg.get("enabled", False)):
        expected_km = 0.0
        for prev_stop, next_stop in zip(stops[:-1], stops[1:]):
            planned_distance = prev_stop.get("leg_dist_km_to_next")
            if planned_distance is not None:
                expected_km += max(0.0, float(planned_distance))
                continue
            prev, nxt = int(prev_stop["node"]), int(next_stop["node"])
            if prev != nxt:
                expected_km += float(distance_lookup.get((prev, nxt), 0.0))
        threshold_km = float(_pretrip_cfg.get("threshold_km", 30.0))
        coef_pp_per_km = float(_pretrip_cfg.get("extra_pp_per_km", 0.5))
        ceiling_pp = float(_pretrip_cfg.get("max_extra_pp", 25.0))
        extra_pp = min(ceiling_pp, max(0.0, coef_pp_per_km * (expected_km - threshold_km)))
        if extra_pp > 0.0:
            agent.home_charging_trigger_soc_percent = min(
                100.0,
                float(agent.home_charging_trigger_soc_percent) + extra_pp,
            )

    movement_events = []
    parking_events = []
    charging_events = []
    stranded_events = []
    deferred_events = []
    recovery_actions = []
    state_segments = []
    trace = {
        "agent_id": int(agent.agent_id),
        "day": int(day),
        "day_type": str(day_type),
        "occupation": str(agent.occupation),
        "vehicle_class": str(agent.vehicle_class),
        "start_soc_percent": start_soc_percent,
        "distance_km": 0.0,
        "driving_energy_kwh": 0.0,
        "charged_energy_kwh": 0.0,
        "public_charges": 0,
        "home_charges": 0,
        "work_charges": 0,
        "stranded_events": 0,
        "min_soc_percent_during_day": float(start_soc_percent),
        "battery_depleted_events": 0,
        "critical_state_reached_today": 0,
        "deferred_events": 0,
        "skipped_charge_events": 0,
        "trip_count": int(num_trips),
        "chain_type": str(chain_type),
        "first_departure_time_h": float(current_time_h),
    }

    if causal:
        current_time_h = max(current_time_h, float(scenario_config.get("_causal_day_start_h", 0.)))
    initial_stop = dict(scenario_config.get('_causal_position',stops[0])) if causal else stops[0]
    if causal:
        scenario_config['_causal_position']=dict(initial_stop)
        if int(day)==1:scenario_config['_causal_runtime'].initial_positions[int(agent.agent_id)]=dict(initial_stop)
        if scenario_config.get('_causal_immobilised',False):
            stops=[initial_stop];current_time_h=max(24.,current_time_h)
            trace['trip_count']=0;trace['chain_type']='immobilised';trace['first_departure_time_h']=None
    initial_label = str(initial_stop["label"])
    initial_node = int(initial_stop["node"])
    initial_district = int(initial_stop["district"])

    # CL BUG-8 / overnight home charging: agents start each day at home (chain
    # constraint). CO's trip-anchored loop never fires charging for the [0,
    # first_departure] window, so agents wake up at whatever SOC they went to
    # bed at. With an outage in the agent's home district, refuse the charge.
    # Concurrency detail: a naïve "all start at t=0" schedule produces an
    # artificial midnight peak of N_home-chargers × 11 kW because every
    # triggered agent plugs in at the same instant. Real arrivals are spread
    # across the previous evening. Model this by sampling a uniform "plug-in
    # time" so that charging ENDS by current_time_h (first trip) and STARTS
    # somewhere in [0, current_time_h - charge_duration]. Deterministic per
    # agent via the caller's rng.
    overnight_home_charge_start_h = 0.0
    overnight_home_charge_end_h = 0.0
    from evcn.simulation.causal_positions import is_physically_home
    overnight_location_valid = not causal or (not scenario_config.get('_causal_immobilised',False) and is_physically_home(initial_stop,agent))
    if current_time_h > 0.0 and initial_label == "H" and agent.has_home_charging and overnight_location_valid:
        # separate trigger threshold for the OVERNIGHT branch.
        # Default falls back to the per-agent home_charging_trigger (legacy
        # behaviour). When `overnight_home_trigger_soc_percent` is explicitly set
        # (e.g. 50.0), the agent only plugs in overnight if returning home with
        # SOC < that threshold — avoids the "every agent ends at 100 %" pattern.
        _overnight_trig_override = charging_cfg.get("overnight_home_trigger_soc_percent")
        if _overnight_trig_override is not None:
            home_trigger_soc = float(_overnight_trig_override)
        else:
            home_trigger_soc = float(agent.home_charging_trigger_soc_percent)
        home_target_soc = float(charging_cfg.get("home_target_soc_percent", 90.0))
        # probe at the END of the overnight window — by
        # the time the agent unplugs and leaves, were they aware of the outage?
        # If yes, they would have pre-emptively stopped at the cap. The probe
        # at hour `current_time_h` represents the awareness state when the
        # agent finishes the overnight charge (and before they start the day).
        home_target_soc = apply_partial_charging_cap(
            float(home_target_soc),
            float(agent.current_soc_percent),
            scenario_config,
            int(day),
            (0.0 if causal else max(0.0, float(current_time_h) - 1e-3)),
        )
        home_power_kw = float(charging_cfg.get("home_charge_power_kw", 11.0))
        charge_efficiency_overnight = float(charging_cfg.get("charge_efficiency", 0.90))
        # 2026-04-30 OVERNIGHT DEAD-CHARGER GATE:
        # The overnight charge spans [0, current_time_h]. Block the charge if
        # the home district is dead at *any* point in that window from the
        # configured outage (physical truth — the bus had no electricity).
        # load-shed events are unannounced 15-min rolling
        # windows; the agent has no advance knowledge and so should not have
        # their willingness to plug in overnight conditioned on the shed
        # oracle. Live shed bins are still honoured at the execute-phase via
        # `current_shed_districts → shed_dead_charger`.
        outage_on_home = available_service_window(
            day, 0.0, current_time_h, int(agent.home_district),
            scenario_config.get("outage"),
        ) < current_time_h - 1e-9
        if (
            (causal or not outage_on_home)
            and float(agent.current_soc_percent) < home_trigger_soc
        ):
            available_energy_kwh = current_time_h * home_power_kw * charge_efficiency_overnight
            needed_soc = max(0.0, home_target_soc - float(agent.current_soc_percent))
            needed_energy_kwh = (needed_soc / 100.0) * float(agent.battery_capacity_kwh)
            delivered_kwh = min(available_energy_kwh, needed_energy_kwh)
            if delivered_kwh > 0.01:
                soc_before_overnight = float(agent.current_soc_percent)
                if not causal:
                    agent.current_soc_percent = min(
                        100.0, soc_before_overnight + 100.0 * delivered_kwh / float(agent.battery_capacity_kwh))
                overnight_charge_duration_h = delivered_kwh / (
                    home_power_kw * charge_efficiency_overnight
                )
                # Stagger within [0, current_time_h - duration] so the load is
                # spread across the overnight window rather than all concentrated
                # at t=0. Seeded by the caller's agent_rng -> deterministic.
                slack_h = max(0.0, float(current_time_h) - float(overnight_charge_duration_h))
                overnight_home_charge_start_h = float(rng.uniform(0.0, slack_h)) if slack_h > 0.0 else 0.0
                overnight_home_charge_end_h = min(
                    float(current_time_h),
                    overnight_home_charge_start_h + float(overnight_charge_duration_h),
                )
                overnight_causal_result = None
                if causal:
                    overnight_home_charge_start_h = max(overnight_home_charge_start_h, float(scenario_config.get("_causal_day_start_h", 0.)))
                    yield from pause_at(scenario_config, overnight_home_charge_start_h)
                    offset = (int(day)-1)*24.
                    overnight_causal_result = yield ChargeRequest(
                        agent, int(day), offset+overnight_home_charge_start_h,
                        offset+current_time_h, int(agent.home_district), None,
                        int(agent.home_node), home_power_kw, charge_efficiency_overnight,
                        needed_energy_kwh, None, 'home', 'L1_home_overnight')
                    delivered_kwh = float(overnight_causal_result['energy_kwh'])
                    overnight_home_charge_start_h = float(overnight_causal_result['start_h'])-offset
                    overnight_home_charge_end_h = float(overnight_causal_result['end_h'])-offset
                overnight_home_charge_event = {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "district_id": int(agent.home_district),
                    "station_id": None,
                    "node": int(agent.home_node),
                    "start_time_h": float(overnight_home_charge_start_h),
                    "end_time_h": float(overnight_home_charge_end_h),
                    "energy_kwh": float(delivered_kwh),
                    "power_kw": float(home_power_kw),
                    "grid_power_kw": float(home_power_kw),
                    "location_kind": "home",
                    "layer": "L1_home_overnight",
                    # home charging is NOT free. Apply the household
                    # tariff knob so cost accounting is correct. Default 0.0
                    # for back-compat; scenarios should set
                    # `home_charge_tariff_eur_per_kwh` (e.g. 0.30 €/kWh).
                    "tariff_eur_per_kwh": float(charging_cfg.get("home_charge_tariff_eur_per_kwh", 0.0)),
                    "service_start_time_h": float(overnight_home_charge_start_h),
                    "requested_start_time_h": 0.0,
                    "queue_wait_h": 0.0,
                    "available_charge_window_h": float(current_time_h),
                    "target_soc_percent": float(home_target_soc),
                    "energy_needed_kwh": float(needed_energy_kwh),
                    "soc_before_charge_percent": float(soc_before_overnight),
                    "soc_after_charge_percent": float(agent.current_soc_percent),
                }
                if overnight_causal_result is not None:
                    overnight_home_charge_event.update(interruption_reason=overnight_causal_result['interruption_reason'], unserved_energy_kwh=overnight_causal_result['unserved_energy_kwh'])
                if delivered_kwh > 1e-9:
                    charging_events.append(overnight_home_charge_event)
                trace["charged_energy_kwh"] += float(delivered_kwh)
                trace["home_charges"] += 1
                start_soc_percent = float(agent.current_soc_percent)
                if not causal:
                    trace["start_soc_percent"] = start_soc_percent
                if overnight_home_charge_start_h > 1e-9:
                    _append_state_segment(
                        state_segments,
                        start_time_h=0.0,
                        end_time_h=float(overnight_home_charge_start_h),
                        state="parking",
                        district_id=int(agent.home_district),
                        node_id=int(agent.home_node),
                        location_label=str(initial_label),
                        soc_start_percent=float(soc_before_overnight),
                        soc_end_percent=float(soc_before_overnight),
                    )
                    parking_events.append(
                        {
                            "agent_id": int(agent.agent_id),
                            "day": int(day),
                            "district_id": int(initial_district),
                            "node_id": int(initial_node),
                            "location_label": str(initial_label),
                            "start_time_h": 0.0,
                            "end_time_h": float(overnight_home_charge_start_h),
                        }
                    )
                _append_state_segment(
                    state_segments,
                    start_time_h=float(overnight_home_charge_start_h),
                    end_time_h=float(overnight_home_charge_end_h),
                    state="charging",
                    district_id=int(agent.home_district),
                    node_id=int(agent.home_node),
                    location_label=str(initial_label),
                    soc_start_percent=float(soc_before_overnight),
                    soc_end_percent=float(agent.current_soc_percent),
                )

    if current_time_h > 0.0:
        # Parking segment covers any remaining time after overnight charging.
        if overnight_home_charge_end_h < current_time_h - 1e-9:
            parking_events.append(
                {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "district_id": int(initial_district),
                    "node_id": int(initial_node),
                    "location_label": str(initial_label),
                    "start_time_h": float(overnight_home_charge_end_h),
                    "end_time_h": float(current_time_h),
                }
            )
            _append_state_segment(
                state_segments,
                start_time_h=float(overnight_home_charge_end_h),
                end_time_h=float(current_time_h),
                state="parking",
                district_id=int(initial_district),
                node_id=int(initial_node),
                location_label=str(initial_label),
                soc_start_percent=float(agent.current_soc_percent),
                soc_end_percent=float(agent.current_soc_percent),
            )

    if (causal and using_population_daily_plan and len(stops) >= 2 and not scenario_config.get('_causal_immobilised', False)
            and bool((scenario_config.get('trip_chain') or {}).get('return_to_plan_start', True))
            and not _dev15_at_planned_origin(scenario_config['_causal_position'], stops[0])):
        # a plan that ended the previous day away from its first stop (usually home) left the car there, and the
        # first leg then skipped the plan's first stop (3.8% of present-day plans; for 0.6% the car never re-entered Berlin).
        # The car now drives back to the plan's first stop first, timed to arrive by the plan's first departure (never
        # before the day's start); if it runs empty it is towed the rest of the way (recorded like other tows).
        _pos = dict(scenario_config['_causal_position']); _first = stops[0]
        _rid, _route = scenario_config['_route_registry'].between(
            _pos['node'], int(_first['node']),
            None if _pos.get('x') is None else (_pos['x'], _pos['y']),
            None if _first.get('x') is None else (_first['x'], _first['y']))
        _km, _tt = float(_route['distance_km']), float(_route['travel_time_h'])
        _runtime = scenario_config['_causal_runtime']; _offset = (int(day) - 1) * 24.
        _horizon = float(scenario_config['_causal_horizon_h'])
        _dep = max(_runtime.now - _offset, float(current_time_h) - _tt)
        if (_km > 0. or _tt > 0.) and _offset + _dep < _horizon - 1e-9:
            yield from pause_at(scenario_config, _dep)
            _soc0 = float(agent.current_soc_percent)
            _dr = yield DriveRequest(agent, int(day), _offset + _dep, _offset + _dep + _tt,
                (agent.energy_consumption_kwh_100km / 100.0) * _km,
                {'agent_id': int(agent.agent_id), 'day': int(day), 'origin_node': int(_pos['node']),
                 'origin_district': int(_pos['district']), 'destination_node': int(_first['node']),
                 'destination_district': int(_first['district']), 'origin_label': str(_pos.get('label')),
                 'destination_label': str(_first['label']), 'distance_km': _km, 'route_id': _rid,
                 'soc_start_percent': _soc0, 'reason': 'return_to_plan_start'})
            _arr = float(_dr['end_h']) - _offset
            if _dr['fraction'] >= 1. - 1e-9:
                scenario_config['_causal_position'] = dict(_first)
            elif _dr.get('outcome') != 'simulation_horizon' and _runtime.now < _horizon - 1e-9:
                _rest = 1. - float(_dr['fraction'])
                _tow_end = yield from _causal_tow(scenario_config, agent, int(day), _km * _rest, _tt * _rest, _pos,
                    int(_first['node']), int(_first['district']), str(_first['label']), _rid,
                    'battery_depleted_towed_to_plan_start', route_fraction_start=float(_dr['fraction']))
                _arr = _tow_end - _offset; scenario_config['_causal_position'] = dict(_first)
                _dev39_recovery_charge(scenario_config, agent, int(day), int(_first['node']), int(_first['district']), charging_events, trace)
            _crit = float(scenario_config.get("charging_parameters", {}).get("stranded_soc_floor_percent", 5.0))
            if float(agent.current_soc_percent) < _crit and _soc0 >= _crit and not trace["critical_state_reached_today"]:
                stranded_events.append({"agent_id": int(agent.agent_id), "day": int(day), "time_h": float(_arr),
                    "district_id": int(_first['district']), "node_id": int(_first['node']),
                    "location_label": str(_first['label']),
                    "reason": "battery_depleted" if float(agent.current_soc_percent) <= 0.0 else "battery_critical_in_trip",
                    "soc_percent": float(agent.current_soc_percent)})
                trace["stranded_events"] += 1; trace["battery_depleted_events"] += 1; trace["critical_state_reached_today"] = 1
            current_time_h = max(float(current_time_h), _arr)
    yield from pause_at(scenario_config, current_time_h)
    if causal and outage_behaviour_cfg and not using_population_daily_plan:
        known = _trip_adaptation_outage_districts(scenario_config, int(day), float(current_time_h))
        if known:
            chain_type = apply_outage_travel_behaviour(chain_type=chain_type, occupation=str(agent.occupation),
                work_district=None if agent.work_district is None else int(agent.work_district),
                home_district=int(agent.home_district), outage_districts=set(known),
                outage_behaviour_cfg=outage_behaviour_cfg, rng=rng).replace('O*','O')
            stops = _labels_to_stop_dicts(_chain_to_stops(chain_type), agent)
            trace['chain_type'] = chain_type
    next_departure_station = None
    for leg_idx, (origin_stop, destination_stop) in enumerate(zip(stops[:-1], stops[1:])):
        events_before_stop = len(charging_events)
        origin_label = str(origin_stop["label"])
        destination_label = str(destination_stop["label"])
        origin_node = int(origin_stop["node"])
        destination_node = int(destination_stop["node"])
        origin_district = int(origin_stop["district"])
        destination_district = int(destination_stop["district"])
        if causal:
            current_time_h=max(current_time_h,scenario_config['_causal_runtime'].now-(int(day)-1)*24.)
        yield from pause_at(scenario_config, current_time_h)
        if causal and scenario_config['_causal_runtime'].now>=float(scenario_config['_causal_horizon_h'])-1e-9:
            break  # no new leg at or after the simulation horizon (the day returns its truncated result)
        departure_soc_percent = float(agent.current_soc_percent)

        planned_distance = origin_stop.get("leg_dist_km_to_next")
        planned_travel_time = origin_stop.get("leg_travel_time_h_to_next")
        if planned_distance is not None:
            distance_km = max(0.0, float(planned_distance))
            travel_time_h = (
                max(0.0, float(planned_travel_time))
                if planned_travel_time is not None
                else distance_km / 30.0
            )
        elif origin_node == destination_node:
            # Berlin same-district fix: when origin and destination collapse
            # to the same PGR-center node, the OD lookup is 0 km — but the
            # agent has real per-activity coords (home_x/y, work_x/y, shop_x/y)
            # from MATSim. Fall back to Euclidean × 1.3 detour.
            ax = origin_stop.get("x", getattr(agent, f"{origin_label.lower()}_x", None))
            ay = origin_stop.get("y", getattr(agent, f"{origin_label.lower()}_y", None))
            bx = destination_stop.get("x", getattr(agent, f"{destination_label.lower()}_x", None))
            by = destination_stop.get("y", getattr(agent, f"{destination_label.lower()}_y", None))
            if ax is not None and ay is not None and bx is not None and by is not None:
                distance_km = ((bx - ax)**2 + (by - ay)**2) ** 0.5 / 1000.0 * 1.3
                # 30 km/h average city speed for the intra-district fallback
                travel_time_h = distance_km / 30.0
            else:
                distance_km = 0.0
                travel_time_h = 0.0
        else:
            distance_km = float(distance_lookup[(origin_node, destination_node)])
            travel_time_h = float(travel_time_lookup[(origin_node, destination_node)])
        departure_route_id = None
        departure_origin = dict(origin_stop)
        if causal:
            departure_origin = dict(scenario_config.get('_causal_position', origin_stop))
            if next_departure_station is not None:
                station = next(s for rows in station_inventory_by_node.values() for s in rows if int(s['station_id'])==int(next_departure_station))
                departure_origin = {'node':int(station['node']), 'district':int(station['district_id']), 'label':'public_station'}
                if get_access(charging_cfg) is not None:
                    site=get_access(charging_cfg).sites[int(next_departure_station)]
                    departure_origin.update(x=float(site['x_25832']),y=float(site['y_25832']))
            departure_route_id, actual_route = scenario_config['_route_registry'].between(
                departure_origin['node'], destination_node,
                None if departure_origin.get('x') is None else (departure_origin['x'],departure_origin['y']),
                None if destination_stop.get('x') is None else (destination_stop['x'],destination_stop['y']))
            if planned_distance is not None and _dev15_at_planned_origin(departure_origin, origin_stop):
                pass  # the car is at the planned origin, so the activity trip keeps the plan's leg distance and time (MATSim-routed, as the original Berlin engine); the route is geometry only
            else:
                distance_km, travel_time_h = actual_route['distance_km'], actual_route['travel_time_h']
            next_departure_station = None
        if next_departure_station is not None and get_access(charging_cfg) is not None:
            outgoing = get_access(charging_cfg).route_from_station(
                next_departure_station, destination_stop["x"], destination_stop["y"])
            if not math.isfinite(outgoing.distance_km):
                raise ValueError("No directed route from charging site to next activity")
            distance_km, travel_time_h = outgoing.distance_km, outgoing.travel_time_h
            next_departure_station = None
        arrival_time_h = current_time_h + travel_time_h if causal else min(24.0, current_time_h + travel_time_h)
        energy_driving_kwh = (agent.energy_consumption_kwh_100km / 100.0) * distance_km
        _towed=False
        if causal:
            offset=(int(day)-1)*24.
            _planned_km,_planned_h=float(distance_km),float(arrival_time_h-current_time_h)
            drive_result = yield DriveRequest(agent,int(day),offset+current_time_h,offset+arrival_time_h,
                energy_driving_kwh,{'agent_id':int(agent.agent_id),'day':int(day),
                    'origin_node':int(departure_origin['node']),'origin_district':int(departure_origin['district']),
                    'destination_node':destination_node,'destination_district':destination_district,
                    'origin_label':str(departure_origin['label']),'destination_label':destination_label,
                    'distance_km':distance_km,'route_id':departure_route_id,
                    'soc_start_percent':float(agent.current_soc_percent),'reason':'activity_trip'})
            distance_km*=float(drive_result['fraction'])
            energy_driving_kwh=float(drive_result['energy_kwh'])
            arrival_time_h=float(drive_result['end_h'])-offset
            travel_time_h=arrival_time_h-current_time_h
            pre_clamp_soc=float(agent.current_soc_percent)
            if drive_result['fraction']>=1.-1e-9:scenario_config['_causal_position']=dict(destination_stop)
            elif drive_result.get('outcome')!='simulation_horizon' and scenario_config['_causal_runtime'].now<float(scenario_config['_causal_horizon_h'])-1e-9:
                # recovered to the planned destination instead of immobilised forever
                _rest=1.-float(drive_result['fraction'])
                _tow_end=yield from _causal_tow(scenario_config,agent,int(day),_planned_km*_rest,_planned_h*_rest,
                    departure_origin,destination_node,destination_district,destination_label,departure_route_id,
                    'battery_depleted_towed_to_destination',route_fraction_start=float(drive_result['fraction']))
                arrival_time_h=_tow_end-offset;scenario_config['_causal_position']=dict(destination_stop);_towed=True
                _dev39_recovery_charge(scenario_config,agent,int(day),int(destination_node),int(destination_district),charging_events,trace)
        else:
            soc_drop_percent = 100.0 * energy_driving_kwh / agent.battery_capacity_kwh
            pre_clamp_soc = float(agent.current_soc_percent) - soc_drop_percent
            agent.current_soc_percent = max(0.0, pre_clamp_soc)
        arrival_soc_percent = float(agent.current_soc_percent)
        if arrival_soc_percent < trace["min_soc_percent_during_day"]:
            trace["min_soc_percent_during_day"] = arrival_soc_percent
        _crit_floor = float(scenario_config.get("charging_parameters", {})
                            .get("stranded_soc_floor_percent",
                                 scenario_config.get("charging_parameters_override", {})
                                 .get("stranded_soc_floor_percent", 5.0)))
        if pre_clamp_soc < _crit_floor and not trace["critical_state_reached_today"]:
            _reason = "battery_depleted" if pre_clamp_soc <= 0.0 else "battery_critical_in_trip"
            stranded_events.append(
                {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "time_h": float(arrival_time_h),
                    "district_id": int(destination_district),
                    "node_id": int(destination_node),
                    "location_label": str(destination_label),
                    "reason": _reason,
                    "soc_percent": float(arrival_soc_percent),
                }
            )
            trace["stranded_events"] += 1
            trace["battery_depleted_events"] += 1
            trace["critical_state_reached_today"] = 1
        trace["distance_km"] += distance_km
        trace["driving_energy_kwh"] += energy_driving_kwh
        if travel_time_h > 0.0 or distance_km > 0.0:
            movement_events.append(
                {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "origin_district": int(origin_district),
                    "destination_district": int(destination_district),
                    "origin_node": int(origin_node),
                    "destination_node": int(destination_node),
                    "origin_label": str(origin_label),
                    "destination_label": str(destination_label),
                    "distance_km": float(distance_km),
                    "travel_time_h": float(travel_time_h),
                    "soc_start_percent": float(departure_soc_percent),
                    "soc_end_percent": float(arrival_soc_percent),
                    "start_time_h": float(current_time_h),
                    "end_time_h": float(arrival_time_h),
                }
            )
            if causal:
                movement_events[-1].update(route_id=departure_route_id, origin_node=int(departure_origin['node']), origin_district=int(departure_origin['district']), energy_kwh=float(energy_driving_kwh))
            _append_state_segment(
                state_segments,
                start_time_h=float(current_time_h),
                end_time_h=float(arrival_time_h),
                state="driving",
                district_id=int(destination_district),
                node_id=int(destination_node),
                location_label=f"{origin_label}->{destination_label}",
                soc_start_percent=float(departure_soc_percent),
                soc_end_percent=float(arrival_soc_percent),
                origin_label=str(origin_label),
                destination_label=str(destination_label),
            )

        if causal and ((drive_result['fraction']<1.-1e-9 and not _towed) or scenario_config['_causal_runtime'].now>=float(scenario_config['_causal_horizon_h'])-1e-9):
            break
        # D5 commercial parking-duration boost.
        _d5_parking_mult = float(_trip_chain_cfg.get("d5_o_parking_multiplier", 1.0))
        _is_d5_dest = (
            destination_label == "O"
            and int(destination_district if using_population_daily_plan else agent.shop_district) == 5
        )
        if using_population_daily_plan and destination_stop.get("departure_time_h") is not None:
            sampled_parking_h = max(
                0.0,
                float(destination_stop["departure_time_h"]) - float(arrival_time_h),
            )
        else:
            try:
                sampled_parking_h = float(sample_parking_duration(
                    destination_label, agent.occupation, day_type, rng=rng,
                    d5_o_parking_multiplier=_d5_parking_mult,
                    is_d5_destination=_is_d5_dest,
                    work_mean_override_h=_trip_chain_cfg.get("full_time_work_stay_mean_h"),  
                ))
            except ValueError:
                if using_population_daily_plan and destination_label == "W":
                    sampled_parking_h = float(sample_parking_duration(
                        "O", agent.occupation, day_type, rng=rng,
                        d5_o_parking_multiplier=_d5_parking_mult,
                        is_d5_destination=_is_d5_dest,
                        work_mean_override_h=_trip_chain_cfg.get("full_time_work_stay_mean_h"),  
                    ))
                else:
                    raise
        if leg_idx == len(stops) - 2:
            # terminal home stay extends through the night
            # past midnight to the next morning's first trip. Without this
            # extension, an agent arriving home at 19:00 saw parking_duration
            # capped at 5h (until midnight), failed the home_min_parking_h=6
            # gate, and never fired daytime L1_home — silently killing every
            # post-commute home-charging burst. The actual energy/charge
            # window is still capped at 24-arrival inside _execute_charge,
            # so no double-count vs next day's overnight branch.
            _terminal_overnight_extension_h = float(
                charging_cfg.get("terminal_overnight_extension_h", 6.0)
            )
            if destination_label == "H":
                _overnight_floor = max(0.0, 24.0 - arrival_time_h) + _terminal_overnight_extension_h
                sampled_parking_h = max(sampled_parking_h, _overnight_floor)
            else:
                sampled_parking_h = max(sampled_parking_h, max(0.0, 24.0 - arrival_time_h))
                # in chronological plan runs the car stays at a non-home terminal stop until it leaves the next
                # morning (drive back to the plan's first stop, or the first departure). The daily 24:00 floor cut overnight
                # public charging at midnight. Home stops keep the 6 h extension; the next day's overnight branch covers them.
                if (causal and using_population_daily_plan and stops and stops[0].get('departure_time_h') is not None
                        and bool((scenario_config.get('trip_chain') or {}).get('terminal_stay_until_next_departure', True))):
                    _back_h = 0.0
                    if not _dev15_at_planned_origin(destination_stop, stops[0]):
                        _back_h = float(scenario_config['_route_registry'].between(
                            int(destination_stop['node']), int(stops[0]['node']),
                            None if destination_stop.get('x') is None else (destination_stop['x'], destination_stop['y']),
                            None if stops[0].get('x') is None else (stops[0]['x'], stops[0]['y']))[1]['travel_time_h'])
                    sampled_parking_h = max(sampled_parking_h, float(stops[0]['departure_time_h']) + 24.0 - _back_h - float(arrival_time_h))

        if leg_idx + 1 < len(stops) - 1:
            next_stop = stops[leg_idx + 2]
            next_label = str(next_stop["label"])
            next_node = int(next_stop["node"])
            planned_next_distance = destination_stop.get("leg_dist_km_to_next")
            if planned_next_distance is not None:
                next_trip_distance_km = max(0.0, float(planned_next_distance))
            else:
                next_trip_distance_km = 0.0 if destination_node == next_node else float(distance_lookup[(destination_node, next_node)])
            next_trip_in_h = sampled_parking_h
        else:
            next_trip_distance_km = 0.0
            next_trip_in_h = max(2.0, 24.0 - arrival_time_h)
            if bool(charging_cfg.get("terminal_lookahead", True)):
                # at the day's last stop the next trip is tomorrow's first trip. It was set to 0, so the
                # "will I reach my next stop with > 10%?" check never fired overnight: long-distance commuters without a
                # home charger came home with ~25% and ran empty the next morning (masked in free access, where the
                # far charger chosen by waiting probability happened to trigger evening charging).
                try:
                    if using_population_daily_plan and stops and stops[0].get("leg_dist_km_to_next") is not None:
                        next_trip_distance_km = float(stops[0]["leg_dist_km_to_next"])
                        if not _dev15_at_planned_origin(destination_stop, stops[0]) and causal:
                            next_trip_distance_km += float(scenario_config['_route_registry'].between(
                                int(destination_stop['node']), int(stops[0]['node']),
                                None if destination_stop.get('x') is None else (destination_stop['x'], destination_stop['y']),
                                None if stops[0].get('x') is None else (stops[0]['x'], stops[0]['y']))[1]['distance_km'])
                    elif len(stops) >= 2 and int(destination_node) != int(stops[1]["node"]):
                        next_trip_distance_km = float(distance_lookup.get((int(destination_node), int(stops[1]["node"])), 0.0))
                except Exception:
                    next_trip_distance_km = 0.0

        # 2026-04-30 PHASE-A AWARENESS-LAG FIX (point 2):
        # The outage is communicated by the DSO with `awareness_delay_after_outage_start_h`
        # of lag (typically 1 h). For station-selection / candidate-filter
        # purposes the agent should use the PERCEIVED outage districts (empty
        # during the lag window) so they may still attempt to charge in the
        # outage district during the first hour. The PHYSICAL outage gates
        # are applied at the execute phase below.
        physical_outage_districts = outage_districts_at(
            day=day,
            hour_in_day=arrival_time_h,
            outage_config=scenario_config["outage"],
        )
        current_outage_districts = perceived_outage_districts_at(
            scenario_config=scenario_config,
            day=int(day),
            hour_in_day=float(arrival_time_h),
        )
        # Account for the active load-shedding supply window.
        # Load-shed events are 15-min rolling blackouts that are NOT announced
        # to the public (unlike the named scenario outage, which the DSO
        # communicates with a configurable 1-h awareness lag). Agents
        # therefore do NOT pre-emptively avoid the shed district during
        # station selection; they only discover the dead charger upon
        # arrival.
        # Compute the set of districts that are currently shed at this
        # decision time and pass it forward as `current_shed_districts`. It
        # is consulted at the *execute* phase below, NOT in the candidate
        # filter — that is the realistic behaviour for an unannounced
        # rolling outage.
        current_shed_districts: set[int] = set()
        _shed_state_lookup = scenario_config.get("_shed_state")
        if _shed_state_lookup is not None and getattr(_shed_state_lookup, "_active_shed_district", None) is not None:
            current_shed_districts.add(int(_shed_state_lookup._active_shed_district))
        _shed_oracle = None if causal else scenario_config.get("_shed_schedule_oracle")
        if _shed_oracle:
            _abs_h = (int(day) - 1) * 24.0 + float(arrival_time_h)
            for sd, s_h, e_h in _shed_oracle:
                if s_h <= _abs_h < e_h:
                    current_shed_districts.add(int(sd))
        # 2026-04-30 RELAY-TRIP CHARGER-ISOLATION FIX (point 4):
        # When a relay has tripped a feeder line, the chargers downstream of
        # that line are without electricity. Build the set of districts whose
        # bus has lost AT LEAST ONE incoming line to a relay trip — agents
        # who target a station in such a district should fail at execute
        # time (the agent doesn't know in advance, same semantic as shed).
        # NOTE: This is a coarse approximation — a real model would mark
        # specific stations downstream of the tripped line, not the whole
        # district. We use district-level isolation because (a) our network
        # has only 3 lines feeding D3 (L1, L4, L6) and the relay
        # implementation in this paper trips L3 only, so the approximation
        # rarely changes results; (b) finer-grained gating requires
        # station→line topology which is not currently exposed.
        # 2026-05-16 REALISTIC RELAY DEAD-CHARGER GATE (replaces the old
        # tripped-line→to-bus heuristic). A district's chargers are relay-dead
        # only if removing the relay-tripped lines genuinely disconnects its
        # bus from ALL generation (ext_grid slack OR local generators) — a
        # topology connectivity test computed in master._run_daily_power_flow.
        # The old heuristic spuriously blacked out buses (e.g. slack bus 1,
        # and district 2 which hosts ~150 MW of local generation) that
        # physically cannot lose power from a single line trip. The published
        # set is keyed PER TIME BIN so a relay trip that auto-resets within
        # 8 h does not contaminate a whole subsequent day. Agents read the
        # previous day's per-bin set at the bin matching their arrival
        # (relay state is latched/slowly varying, so same-bin-previous-day
        # is a faithful proxy; the agent never has foreknowledge — the gate
        # only bites at execute time on arrival).
        _relay_by_bin = {} if causal else (scenario_config.get("_relay_isolated_by_bin") or {})
        if _relay_by_bin:
            _arr_bin = max(
                0,
                min(
                    int((float(arrival_time_h) * 60.0) // time_step_minutes),
                    int((24 * 60) / time_step_minutes) - 1,
                ),
            )
            current_relay_isolated_districts: set[int] = set(
                _relay_by_bin.get(_arr_bin, set()) or set()
            )
        else:
            current_relay_isolated_districts = set(
                (scenario_config['_causal_runtime'].grid.relay_dead if causal else scenario_config.get("_relay_voltage_isolated_districts", set())) or set()
            )
        # phase-conditional cross-district search rule.
        # Outside elevated window: stay within {home, work, shop, current
        # destination} (unless leaving soon — covered by the destination set
        # already). Inside elevated window OR L0 active: search is OPEN to
        # all non-outage districts (the agent will drive farther under panic).
        _ss_cfg2 = scenario_config.get("station_selection", {}) or {}
        _allowed_districts: set[int] | None = None
        _ra_excluded_nodes: set[int] = set()  # X.27 RA(B): congested nodes in RA target district
        _in_elev_for_search = is_in_elevated_window(
            scenario_config, int(scenario_config.get("_current_day", 1)),
            float(arrival_time_h),
        ) and _outage_behaviour_applies(scenario_config)  # dev40-B1 gate
        _energy_to_destination_kwh = (
            (float(agent.energy_consumption_kwh_100km) / 100.0)
            * float(next_trip_distance_km)
        )
        _predicted_soc_at_destination = float(agent.current_soc_percent) - 100.0 * (
            _energy_to_destination_kwh / max(float(agent.battery_capacity_kwh), 1e-9)
        )
        _destination_floor_pp = 100.0 * (1.0 - float(charging_cfg.get("safety_alpha", 0.90)))
        _required_soc_without_station = (
            float(agent.soc_floor_percent)
            + 100.0 * float(charging_cfg.get("safety_margin_fraction_of_battery", 0.10))
        )
        _l0_search_pressure = (
            _predicted_soc_at_destination <= _destination_floor_pp
            or float(agent.current_soc_percent) < _required_soc_without_station
        )
        _open_search = bool(_in_elev_for_search or _l0_search_pressure)
        if _open_search:
            # Open the search to all 6 districts; outage_districts are
            # already excluded downstream by `outage_districts` argument.
            _allowed_districts = None
        elif bool(_ss_cfg2.get("restrict_search_to_known_districts", True)):
            _allowed_districts = {int(agent.home_district)}
            if agent.work_district is not None:
                _allowed_districts.add(int(agent.work_district))
            _allowed_districts.add(int(agent.shop_district))
            _allowed_districts.add(int(destination_district))
        if causal and not _free_access_day and bool(_ss_cfg2.get("physical_nearest_search", True)):
            # with physical access the car must drive to the charger, so limiting the search to the districts it
            # already knows forced detours of 20-113 km (Berlin: 129 access trips > 20 km per 2,000-agent smoke; RBTS dev9:
            # 36 km). The search covers every district except those in outage (excluded downstream).
            _allowed_districts = None
        recovery_decision = None
        if is_evcar_enabled(scenario_config):
            _candidate_districts = None if _open_search else _allowed_districts
            _queue_pressure = _evcar_queue_pressure(node_queue_view, _candidate_districts)
            _grid_stress = 1.0 if (current_shed_districts or current_relay_isolated_districts) else 0.0
            _per_district_state = _build_per_district_state(
                node_queue_view,
                current_outage_districts,
                current_shed_districts,
                current_relay_isolated_districts,
                prev_qos=scenario_config.get("_prev_district_qos"),  
            )
            recovery_decision = build_recovery_decision(
                config=scenario_config,
                agent_id=int(agent.agent_id),
                day=int(day),
                hour_in_day=float(arrival_time_h),
                soc_percent=float(agent.current_soc_percent),
                origin_district=int(destination_district),
                candidate_districts=_candidate_districts,
                outage_districts=current_outage_districts,
                queue_pressure=float(_queue_pressure),
                grid_stress=float(_grid_stress),
                system_state={
                    "per_district_state": _per_district_state,
                    "time_since_outage_h": 0.0,
                    # Closed-loop coupling: True while detector has not yet found
                    # 24h-consecutive in-range across all 5 metrics. Becomes False
                    # the bin after recovery is detected. recovery_active() in
                    # recovery/interface.py reads this when persistent_window_bins
                    # is set, deactivating the controller from that bin onward.
                    "recovery_window_open": (
                        (scenario_config.get("_recovery_state") or {}).get(
                            "recovery_achieved_at_abs_h"
                        )
                        is None
                    ),
                },
            )
            if (
                recovery_decision is not None
                and recovery_decision.active
                and recovery_decision.target_district is not None
                and redistribution_applies_before_station_search(scenario_config, recovery_decision)
            ):
                _allowed_districts = {int(recovery_decision.target_district)}
                # X.27 RA OPTION (B): RA stays
                # a DISTRICT-level controller, but its redistribution
                # output excludes the CONGESTED nodes inside the target
                # district so the herd cannot re-form on a single jammed
                # node (e.g. node 85). The EV still chooses FREELY among
                # the non-congested stations via the normal heuristic.
                # A node is congested when queue_len/chargers >= ratio.
                # Graceful fallback: never exclude ALL nodes of the
                # district (would strand the EV) -> if every node is
                # congested, exclude none (degrade to plain district
                # redistribution).
                _ra_thr = float(
                    scenario_config.get("station_selection", {})
                    .get("ra_congestion_exclude_ratio", 1.0)
                )
                _tgt_d = int(recovery_decision.target_district)
                _tgt_nodes: set[int] = set()
                _cong_nodes: set[int] = set()
                for _nid, _q in node_queue_view.items():
                    if int(getattr(_q, "district_id", -1)) != _tgt_d:
                        continue
                    _tgt_nodes.add(int(_nid))
                    _ch = max(1.0, float(getattr(_q, "num_chargers", 1.0)))
                    _ql = float(getattr(_q, "current_queue_length", 0.0))
                    if _ql / _ch >= _ra_thr:
                        _cong_nodes.add(int(_nid))
                if _cong_nodes and _cong_nodes < _tgt_nodes:
                    _ra_excluded_nodes |= _cong_nodes
        if causal:
            scenario_config['_causal_runtime'].refresh_policy_queues()
        else:
            _refresh_queue_state_for_time(
                station_queues, station_end_times, node_queue_view,
                station_inventory_by_node, float(arrival_time_h),
            )
        selected_node = _select_station_node(
            agent=agent,
            current_node=destination_node,
            graph=graph,
            node_queue_view=node_queue_view,
            outage_districts=current_outage_districts,
            saturation_aware=(bool(scenario_config.get("station_selection", {}).get("saturation_aware", False))
                              and not (causal and not _free_access_day and bool((scenario_config.get("station_selection") or {}).get("physical_nearest_search", True)))),  
            allowed_districts=_allowed_districts,
            excluded_nodes=(_ra_excluded_nodes or None),
        )
        if (selected_node is None and causal and not _free_access_day and get_access(charging_cfg) is None
                and bool(charging_cfg.get("depleted_tow_to_nearest_charger", True))):
            # RBTS analogue of the dev16/dev22 Berlin fallback in physical mode
            selected_node = _nearest_station_node_any_range(graph, node_queue_view, destination_node,
                                                            current_outage_districts, _ra_excluded_nodes)
        selected_station = _choose_station_on_node(
            selected_node=selected_node,
            station_inventory_by_node=station_inventory_by_node,
            station_queues=station_queues,
            station_end_times=station_end_times,
            current_time_h=arrival_time_h,
        )
        if get_access(charging_cfg) is not None:
            selected_station = select_site(charging_cfg, (scenario_config.get('_causal_position',destination_stop) if causal else destination_stop), agent,
                station_inventory_by_node, current_outage_districts, _allowed_districts, _ra_excluded_nodes)
            selected_node = None if selected_station is None else int(selected_station["node"])
        nearest_public_station_id = None if selected_station is None else int(selected_station["station_id"])
        # dynamic pricing multiplier (time-of-day). Scenario-overridable via
        # `dynamic_pricing` block in scenario YAML. Default 1.0 when absent.
        _dp_cfg = scenario_config.get("dynamic_pricing") or charging_cfg.get("dynamic_pricing") or {}
        _dp_mult = _dynamic_pricing_multiplier(hour_in_day=float(arrival_time_h), pricing_cfg=_dp_cfg)
        # extra surge multiplier when the chosen station's district
        # is in the active outage set. Default 1.0 (off). When > 1.0, this
        # routes price-sensitive agents (via FIS-27 cost input) toward
        # non-outage stations during outage events.
        if (
            selected_station is not None
            and current_outage_districts
            and int(selected_station["district_id"]) in set(current_outage_districts)
        ):
            _dp_mult *= float(_dp_cfg.get("outage_surge_multiplier", 1.0))
        normalized_public_cost = 1.0 if selected_station is None else _normalize_public_cost(
            tariff_eur_per_kwh=float(selected_station["tariff_eur_per_kwh"]) * _dp_mult,
            charging_cfg=charging_cfg,
        )
        nearest_station_distance_km = 0.0
        if selected_station is not None and destination_node != int(selected_station["node"]):
            nearest_station_distance_km = float(distance_lookup[(destination_node, int(selected_station["node"]))])

        if selected_station is not None and "_access_distance_km" in selected_station:
            nearest_station_distance_km = float(selected_station["_access_distance_km"])

        will_charge = False
        decision = {"layer": "L3_skip", "will_charge": False}
        if hierarchy_enabled:
            decision = make_hierarchical_charging_decision(
                profile=ChargingProfile(
                    current_soc_percent=float(agent.current_soc_percent),
                    battery_capacity_kwh=float(agent.battery_capacity_kwh),
                    energy_consumption_kwh_100km=float(agent.energy_consumption_kwh_100km),
                    max_charge_power_ac_kw=int(agent.max_charge_power_ac_kw),
                    soc_floor_percent=float(agent.soc_floor_percent),
                    has_home_charging=bool(agent.has_home_charging),
                    has_work_charging=bool(agent.has_work_charging),
                    home_charging_trigger_soc_percent=float(agent.home_charging_trigger_soc_percent),
                ),
                context=ChargingContext(
                    is_home_node=destination_label == "H",
                    is_work_node=destination_label == "W",
                    parking_duration_h=float(sampled_parking_h),
                    normalized_public_cost=float(normalized_public_cost),
                    nearest_public_station_id=nearest_public_station_id,
                    next_charging_opportunity_distance_km=float(
                        (next_trip_distance_km if next_trip_distance_km > 0.0 else nearest_station_distance_km)
                        if bool(charging_cfg.get("next_opportunity_is_next_trip", True)) else  
                        min(
                            next_trip_distance_km if next_trip_distance_km > 0.0 else nearest_station_distance_km,
                            nearest_station_distance_km if nearest_station_distance_km > 0.0 else next_trip_distance_km,
                        )
                    ),
                    next_trip_distance_km=float(next_trip_distance_km),
                    next_trip_in_h=float(next_trip_in_h),
                    # the decision context carries the outage only for drivers who respond
                    # (always under the published uniform model, where _outage_behaviour_applies is True)
                    outage_active=bool(current_outage_districts) and _outage_behaviour_applies(scenario_config),
                    decision_random_draw=float(rng.random()),
                    phase=phase,
                    # behavioural context
                    home_in_outage=(int(agent.home_district) in set(current_outage_districts or set())),
                    outage_imminent_h=(_compute_outage_lead_h(scenario_config, day, arrival_time_h)
                                       if _outage_behaviour_applies(scenario_config) else None),
                    post_outage_rebound_active=(_is_in_rebound_window(scenario_config, day, arrival_time_h)
                                                and _outage_behaviour_applies(scenario_config)),
                    behaviour_cfg=(scenario_config.get("outage_behaviour") or None)
                    if (scenario_config["outage"].get("enabled", False) and _outage_behaviour_applies(scenario_config)) else None,
                ),
                charging_cfg=charging_cfg,
            )
            will_charge = bool(decision["will_charge"])
        else:
            probability = charging_probability_6rule(
                residual_soc_fraction=float(agent.current_soc_percent) / 100.0,
                arrival_soc_fraction=float(agent.current_soc_percent) / 100.0,
            )
            will_charge = nearest_public_station_id is not None and float(rng.random()) < probability
            decision = {
                "layer": "L3_public" if will_charge else "L3_skip",
                "will_charge": will_charge,
                "charge_probability": float(probability),
                "station_id": nearest_public_station_id,
                "alpha": 1.0,
            }

        # private-outage public fallback, ported from the original Berlin engine (BSNAP
        # agent_day 'private_power_outage_public_fallback'). A home/work charge whose district has no
        # supply is a failed private attempt (recorded as a deferred event, not a stranding); the driver
        # then charges publicly with the normal station choice, queue, waiting and retry rules.
        if (will_charge and str(decision.get("layer", "")) in {"L1_home", "L2_work"}
                and bool(charging_cfg.get("private_outage_public_fallback", True))):
            _priv_out = set(current_outage_districts or set()) | set(physical_outage_districts or set())
            _priv_reason = None
            if decision.get("layer") == "L1_home" and int(agent.home_district) in _priv_out:
                _priv_reason = "home_power_outage"
            elif decision.get("layer") == "L2_work" and agent.work_district is not None and int(agent.work_district) in _priv_out:
                _priv_reason = "work_power_outage"
            if _priv_reason is not None:
                if get_access(charging_cfg) is not None:
                    _fb_station = select_site(charging_cfg, (scenario_config.get('_causal_position', destination_stop) if causal else destination_stop), agent,
                        station_inventory_by_node, _priv_out)
                    _fb_node = None if _fb_station is None else int(_fb_station["node"])
                else:
                    _fb_node = _select_station_node(agent=agent, current_node=destination_node, graph=graph,
                        node_queue_view=node_queue_view, outage_districts=_priv_out, saturation_aware=True, allowed_districts=None)
                    _fb_station = None if _fb_node is None else _choose_station_on_node(selected_node=_fb_node,
                        station_inventory_by_node=station_inventory_by_node, station_queues=station_queues,
                        station_end_times=station_end_times, current_time_h=arrival_time_h)
                if _fb_station is not None:
                    deferred_events.append({
                        "agent_id": int(agent.agent_id), "day": int(day), "time_h": float(arrival_time_h),
                        "district_id": int(agent.home_district) if _priv_reason == "home_power_outage" else int(agent.work_district),
                        "node_id": int(destination_node), "location_label": str(destination_label), "reason": _priv_reason,
                        "soc_percent": float(agent.current_soc_percent), "private_outage_public_fallback": True,
                        "fallback_station_id": int(_fb_station["station_id"]),
                    })
                    trace["deferred_events"] += 1
                    selected_station = _fb_station; selected_node = _fb_node
                    nearest_public_station_id = int(_fb_station["station_id"])
                    decision = dict(decision)
                    decision.update({"layer": "L3_public", "station_id": nearest_public_station_id, "charge_power_kw": None,
                                     "private_power_outage_public_fallback": True, "private_power_outage_reason": _priv_reason})
                    _open_search = True

        if will_charge and decision.get("layer") == "L3_public":
            max_public_charges = int(charging_cfg.get("max_voluntary_public_charges_per_day", 1))
            if (max_public_charges >= 0 and int(trace["public_charges"]) >= max_public_charges
                    and not bool(decision.get("private_power_outage_public_fallback", False))):  # fallback exempt (as BSNAP)
                will_charge = False
                decision = dict(decision)
                decision.update(
                    {
                        "will_charge": False,
                        "layer": "L3_skip",
                        "skip_reason": "max_voluntary_public_charges_per_day",
                    }
                )

        # stash a per-session random draw so _execute_charge can
        # decide via Bernoulli whether this session ignores the 80 % cap.
        scenario_config["_session_random_draw"] = float(rng.random())
        _evcar_will_charge_before = bool(will_charge)
        if recovery_decision is not None and recovery_decision.active:
            _service_district = (
                int(selected_station["district_id"])
                if selected_station is not None and "district_id" in selected_station
                else int(destination_district)
            )
            recovery_decision = update_service_for_district(
                recovery_decision,
                config=scenario_config,
                agent_id=int(agent.agent_id),
                day=int(day),
                hour_in_day=float(arrival_time_h),
                service_district=int(_service_district),
                queue_pressure=float(_evcar_queue_pressure(node_queue_view, {int(_service_district)})),
                grid_stress=float(_grid_stress),
            )
            if will_charge:
                _alpha = service_alpha(recovery_decision.service_tier)
                # §4.1 continuous-alpha overlay. When the controller carries a
                # continuous alpha (evcar.alpha_vector path), it wins over the
                # tier-derived alpha.
                if recovery_decision.service_alpha_continuous is not None:
                    _alpha = float(recovery_decision.service_alpha_continuous)
                if _alpha is not None:
                    decision = dict(decision)
                    decision["evcar_service_alpha"] = float(_alpha)
                    decision["evcar_service_tier"] = str(recovery_decision.service_tier)
            recovery_actions.append(
                recovery_decision.action_record(
                    agent_id=int(agent.agent_id),
                    day=int(day),
                    hour_in_day=float(arrival_time_h),
                    origin_district=int(destination_district),
                    selected_district=None if selected_station is None else int(selected_station["district_id"]),
                    will_charge_before=bool(_evcar_will_charge_before),
                    will_charge_after=bool(will_charge and recovery_decision.service_tier != "defer"),
                )
            )
        charge_end_time_h = arrival_time_h
        # 2026-04-30 EXECUTE-PHASE PHYSICAL-CHARGER GATE (points 1, 3, 4):
        # If the agent's selected station is in a district that is physically
        # without electricity at this moment, fail the charge with a
        # descriptive reason. Three sources of physical isolation:
        #   point 1: load-shed window (`current_shed_districts`)
        #   point 3: physical outage during awareness-lag — the agent
        #            attempted the outage district before they knew about
        #            the outage; the bus is dead (`physical_outage_districts`
        #            but NOT in `current_outage_districts`/perceived)
        #   point 4: relay-tripped feeder line isolating the station's
        #            downstream district (`current_relay_isolated_districts`)
        # The agent did not know in advance; they drove to the station and
        # found a dead charger. The existing secondary-search retry loop
        # gives them a chance at a station in a non-isolated district.
        _selected_district = int(selected_station["district_id"]) if (selected_station is not None and "district_id" in selected_station) else None
        _exec_dead_reason = None
        if will_charge and selected_station is not None and _selected_district is not None:
            if _selected_district in current_shed_districts:
                _exec_dead_reason = "shed_dead_charger"
            elif _selected_district in physical_outage_districts and _selected_district not in current_outage_districts:
                # Physical outage active, but agent had not yet perceived it
                # (Phase A pre-awareness). Bus is dead.
                _exec_dead_reason = "phase_a_dead_charger"
            elif _selected_district in current_relay_isolated_districts:
                _exec_dead_reason = "relay_tripped_dead_charger"
        # dead-charger gate applies only to layers that
        # actually use the chosen public station (L0_safety, L3_public). L1_home
        # and L2_work charge at the agent's own home/work charger — the public
        # station's shed/relay status is irrelevant. Ignoring it for those
        # layers eliminates the silent suppression where a transient shed in
        # an unrelated district was wrongly stranding home/work charging.
        # When the gate does fire on L0/L3, the agent now flows into the
        # secondary-search retry loop instead of immediately deferring, so
        # they reroute to a live station in another district. Only mark
        # deferred if every retry also lands on a dead district.
        _decision_layer = str(decision.get("layer", ""))
        _gate_applies = _decision_layer in {"L0_safety", "L3_public"}
        if not _gate_applies:
            _exec_dead_reason = None
        if (
            will_charge
            and recovery_decision is not None
            and recovery_decision.active
            and recovery_decision.service_tier == "defer"
        ):
            _defer_district = (
                int(selected_station["district_id"])
                if selected_station is not None and "district_id" in selected_station
                else int(agent.district_for_label(destination_label))
            )
            _defer_node = (
                int(selected_station.get("node", -1))
                if selected_station is not None
                else int(agent.node_for_label(destination_label))
            )
            charge_payload = {
                "deferred": True,
                "stranded": False,
                "skipped": False,
                "deferred_event": {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "district_id": int(_defer_district),
                    "node": int(_defer_node),
                    "station_id": None if selected_station is None else int(selected_station["station_id"]),
                    "arrival_time_h": float(arrival_time_h),
                    "time_h": float(arrival_time_h),
                    "hour_in_day": float(arrival_time_h),
                    "queue_wait_h": 0.0,
                    "reason": "evcar_defer",
                    "proximate_cause": "evcar_defer",
                    "layer": _decision_layer or "EVCAR_defer",
                    "soc_percent": float(agent.current_soc_percent),
                },
            }
        elif will_charge and _exec_dead_reason is not None and not causal:
            charge_payload = {
                "deferred": True,
                "stranded": False,
                "skipped": False,
                "deferred_event": {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "district_id": int(_selected_district),
                    "node": int(selected_station.get("node", -1)),
                    "station_id": int(selected_station["station_id"]),
                    "arrival_time_h": float(arrival_time_h),
                    "time_h": float(arrival_time_h),
                    "requested_start_time_h": float(arrival_time_h),
                    "hour_in_day": float(arrival_time_h),
                    "queue_wait_h": 0.0,
                    "reason": _exec_dead_reason,
                    "proximate_cause": _exec_dead_reason,
                    "layer": _decision_layer or "L3_public",
                },
            }
        elif will_charge:
            charge_payload = yield from _execute_charge_steps(
                agent=agent,
                destination_label=destination_label,
                arrival_time_h=arrival_time_h,
                parking_duration_h=sampled_parking_h,
                decision=decision,
                selected_station=selected_station,
                station_queues=station_queues,
                station_end_times=station_end_times,
                station_inventory_by_node=station_inventory_by_node,
                node_queue_view=node_queue_view,
                scenario_config=scenario_config,
                partial_charge_alpha=partial_charge_alpha,
                # L1_home/L2_work strand only if home/work is
                # in the *configured physical* outage. Transient sheds and
                # relay-isolation are not propagated to the home/work stranding
                # check anymore — those are 15-min and 8-h transient events
                # respectively, and the agent will retry on the next leg.
                outage_active=bool(current_outage_districts) or bool(physical_outage_districts),
                outage_districts=(set(current_outage_districts or set())
                                   | set(physical_outage_districts or set())),
                distance_lookup=distance_lookup,
                travel_time_lookup=travel_time_lookup,
                unavailable_districts=(set(current_shed_districts or set())
                                       | set(current_relay_isolated_districts or set())),
            )
        if will_charge:
            if causal and charge_payload.get('halt'):
                deferred_events.append(charge_payload['deferred_event'])
                break
            if causal and charge_payload.get('deferred'):
                actual_h = scenario_config['_causal_runtime'].now-(int(day)-1)*24.
                sampled_parking_h = max(0., arrival_time_h+sampled_parking_h-actual_h)
                arrival_time_h = actual_h
                current_shed_districts = ({int(_shed_state_lookup._active_shed_district)} if _shed_state_lookup is not None and _shed_state_lookup._active_shed_district is not None else set())
                current_relay_isolated_districts = set(scenario_config['_causal_runtime'].grid.relay_dead)
                physical_outage_districts = outage_districts_at(int(day),arrival_time_h,scenario_config['outage'])
                current_outage_districts = perceived_outage_districts_at(scenario_config,int(day),arrival_time_h)
            charge_payload = decorate_payload_with_recovery(charge_payload, recovery_decision)
            # secondary search. Fires when:
            #   (a) the first chosen station was busy/queue-overflow → deferred
            #       (original behaviour, L3_public only); OR
            #   (b) the first chosen station was shed/relay/Phase-A dead at
            #       execute time (FIX 3, applies to L0_safety + L3_public).
            # The retry already filters dead alternatives at lines below.
            _ss_cfg = scenario_config.get("station_selection", {}) or {}
            if (
                bool(_ss_cfg.get("secondary_search_on_busy", False))
                and decision.get("layer") in {"L3_public", "L0_safety"}
                and charge_payload.get("deferred")
                and str((charge_payload.get("deferred_event") or {}).get("reason", "")) != "evcar_defer"
            ):
                _excluded = set()
                _retry_failures = []  
                _first_failure = charge_payload.get("deferred_event")  
                _exact_excluded_sites = {int(selected_station["station_id"])} if selected_station else set()
                if selected_node is not None:
                    _excluded.add(int(selected_node))
                _max_retries = effective_secondary_search_max_retries(
                    scenario_config,
                    int(scenario_config.get("_current_day", 1)),
                    float(arrival_time_h),
                    _ss_cfg,
                    l0_active=decision.get("layer") == "L0_safety",
                    stranding_imminent=bool(_l0_search_pressure),
                )
                for _retry in range(_max_retries):
                    _retry_allowed_districts = None if _open_search else _allowed_districts
                    if redistribution_applies_after_failure(scenario_config, recovery_decision):
                        _retry_allowed_districts = {int(recovery_decision.target_district)}
                    _alt_node = _select_station_node(
                        agent=agent,
                        current_node=destination_node,
                        graph=graph,
                        node_queue_view=node_queue_view,
                        outage_districts=current_outage_districts,
                        saturation_aware=True,
                        excluded_nodes=_excluded,
                        allowed_districts=_retry_allowed_districts,
                    )
                    _exact_alt = None
                    if get_access(charging_cfg) is not None:
                        _exact_alt = select_site(charging_cfg, (scenario_config.get('_causal_position',destination_stop) if causal else destination_stop), agent,
                            station_inventory_by_node, current_outage_districts, _retry_allowed_districts, (), _exact_excluded_sites)
                        _alt_node = None if _exact_alt is None else int(_exact_alt["node"])
                    if _alt_node is None:
                        break
                    _alt_station = _choose_station_on_node(
                        selected_node=_alt_node,
                        station_inventory_by_node=station_inventory_by_node,
                        station_queues=station_queues,
                        station_end_times=station_end_times,
                        current_time_h=arrival_time_h,
                    )
                    if get_access(charging_cfg) is not None:
                        _alt_station = _exact_alt
                    if _alt_station is None:
                        _excluded.add(int(_alt_node))
                        continue
                    _exact_excluded_sites.add(int(_alt_station["station_id"]))
                    _alt_decision = dict(decision)
                    _alt_decision["station_id"] = int(_alt_station["station_id"])
                    # PHYSICAL-CHARGER GATE on retries: skip retries that land
                    # on any dead-charger condition (shed / Phase A / relay).
                    _alt_district = int(_alt_station["district_id"]) if "district_id" in _alt_station else None
                    if _alt_district is not None and (
                        _alt_district in current_shed_districts
                        or (_alt_district in physical_outage_districts and _alt_district not in current_outage_districts)
                        or _alt_district in current_relay_isolated_districts
                    ):
                        _excluded.add(int(_alt_node))
                        continue
                    _alt_recovery_decision = recovery_decision
                    if recovery_decision is not None and recovery_decision.active and _alt_district is not None:
                        _alt_recovery_decision = update_service_for_district(
                            recovery_decision,
                            config=scenario_config,
                            agent_id=int(agent.agent_id),
                            day=int(day),
                            hour_in_day=float(arrival_time_h),
                            service_district=int(_alt_district),
                            queue_pressure=float(_evcar_queue_pressure(node_queue_view, {int(_alt_district)})),
                            grid_stress=float(_grid_stress),
                        )
                        _alt_decision.pop("evcar_service_alpha", None)
                        _alt_decision["evcar_service_tier"] = str(_alt_recovery_decision.service_tier)
                        _alt_alpha = service_alpha(_alt_recovery_decision.service_tier)
                        # §4.1 continuous-alpha overlay carries through the
                        # post-failure-retry redirect path.
                        if _alt_recovery_decision.service_alpha_continuous is not None:
                            _alt_alpha = float(_alt_recovery_decision.service_alpha_continuous)
                        if _alt_alpha is None:
                            charge_payload = decorate_payload_with_recovery(
                                {
                                    "deferred": True,
                                    "stranded": False,
                                    "skipped": False,
                                    "deferred_event": {
                                        "agent_id": int(agent.agent_id),
                                        "day": int(day),
                                        "district_id": int(_alt_district),
                                        "node": int(_alt_station.get("node", -1)),
                                        "station_id": int(_alt_station["station_id"]),
                                        "arrival_time_h": float(arrival_time_h),
                                        "time_h": float(arrival_time_h),
                                        "hour_in_day": float(arrival_time_h),
                                        "queue_wait_h": 0.0,
                                        "reason": "evcar_defer",
                                        "proximate_cause": "evcar_defer",
                                        "layer": _decision_layer or "EVCAR_defer",
                                        "soc_percent": float(agent.current_soc_percent),
                                    },
                                },
                                _alt_recovery_decision,
                            )
                            break
                        _alt_decision["evcar_service_alpha"] = float(_alt_alpha)
                    _alt_payload = yield from _execute_charge_steps(
                        agent=agent,
                        destination_label=destination_label,
                        arrival_time_h=arrival_time_h,
                        parking_duration_h=sampled_parking_h,
                        decision=_alt_decision,
                        selected_station=_alt_station,
                        station_queues=station_queues,
                        station_end_times=station_end_times,
                        station_inventory_by_node=station_inventory_by_node,
                        node_queue_view=node_queue_view,
                        scenario_config=scenario_config,
                        partial_charge_alpha=partial_charge_alpha,
                        outage_active=bool(current_outage_districts),
                        outage_districts=set(current_outage_districts or set()),
                        distance_lookup=distance_lookup,
                        travel_time_lookup=travel_time_lookup,
                        unavailable_districts=(set(current_shed_districts or set())
                                               | set(physical_outage_districts or set())
                                               | set(current_relay_isolated_districts or set())),
                    )
                    _alt_payload = decorate_payload_with_recovery(_alt_payload, _alt_recovery_decision)
                    if not _alt_payload.get("deferred") and not _alt_payload.get("stranded", False):
                        charge_payload = _alt_payload
                        if "event" in _alt_payload:
                            _alt_payload["event"]["secondary_search_retry"] = _retry + 1
                        break
                    _excluded.add(int(_alt_node))
                    if _alt_payload.get("deferred") and isinstance(_alt_payload.get("deferred_event"), dict):  
                        _retry_failures.append(dict(_alt_payload["deferred_event"], secondary_search_retry=_retry + 1))
                    if not _alt_payload.get("deferred"):
                        break
                # only the first failure of a secondary-search chain was logged, and none when a
                # retry succeeded, so failed attempts were under-counted. Every failed attempt is now written as a
                # deferral with reason 'secondary_search_failed_attempt' (original reason in retry_failure_reason, attempt
                # index in secondary_search_retry, chain result in retry_chain_outcome). The existing rows and their reasons
                # are unchanged, so KPIs computed from the published reasons do not change; per-attempt reliability can be
                # computed from the added rows.
                _chain_served = not bool(charge_payload.get("deferred")) and not bool(charge_payload.get("stranded", False))
                _log_rows = ([dict(_first_failure, secondary_search_retry=0)] if (_chain_served and isinstance(_first_failure, dict)) else []) + list(_retry_failures)
                for _row in _log_rows:
                    _row = dict(_row)
                    _row["retry_failure_reason"] = str(_row.get("reason", ""))
                    _row["reason"] = "secondary_search_failed_attempt"
                    _row["retry_chain_outcome"] = "served_after_retry" if _chain_served else "failed"
                    deferred_events.append(_row)
            if charge_payload.get("deferred"):
                # deferred != stranded; agent still has SOC headroom.
                deferred_events.append(charge_payload["deferred_event"])
                trace["deferred_events"] += 1
            elif charge_payload.get("skipped"):
                trace["skipped_charge_events"] += 1
            elif charge_payload["stranded"]:
                stranded_events.append(charge_payload["stranded_event"])
                trace["stranded_events"] += 1
                # 2026-05-14: panic_redirect — when home/work charging fails
                # because the home/work feeder is dead, the agent immediately
                # attempts a public-station redirect rather than waiting for
                # SoC to drop to the public-charging trigger. Configurable via
                # charging_parameters_override.panic_redirect_on_intent_failure
                # (default False).
                _strand_reason = str(charge_payload["stranded_event"].get("reason", ""))
                _panic_redirect_enabled = bool(
                    charging_cfg.get("panic_redirect_on_intent_failure", False)
                )
                if _panic_redirect_enabled and _strand_reason in (
                    "home_power_outage",
                    "work_power_outage",
                ):
                    _pr_outage_set = set(current_outage_districts or set()) | set(
                        physical_outage_districts or set()
                    )
                    _pr_node = _select_station_node(
                        agent=agent,
                        current_node=destination_node,
                        graph=graph,
                        node_queue_view=node_queue_view,
                        outage_districts=_pr_outage_set,
                        saturation_aware=True,
                        allowed_districts=None,
                    )
                    _pr_station = None
                    if _pr_node is not None:
                        _pr_station = _choose_station_on_node(
                            selected_node=_pr_node,
                            station_inventory_by_node=station_inventory_by_node,
                            station_queues=station_queues,
                            station_end_times=station_end_times,
                            current_time_h=arrival_time_h,
                        )
                    if get_access(charging_cfg) is not None:
                        _pr_station = select_site(charging_cfg, (scenario_config.get('_causal_position',destination_stop) if causal else destination_stop), agent,
                            station_inventory_by_node, _pr_outage_set)
                        _pr_node = None if _pr_station is None else int(_pr_station["node"])
                    if _pr_station is not None:
                        _pr_alpha = float(
                            charging_cfg.get("fast_charger_target_soc_percent", 80.0)
                        ) / 100.0
                        _pr_decision = {
                            "will_charge": True,
                            "layer": "L3_public",
                            "alpha": _pr_alpha,
                            "charge_power_kw": None,
                            "station_id": int(_pr_station["station_id"]),
                            "panic_redirect": True,
                        }
                        _pr_payload = yield from _execute_charge_steps(
                            agent=agent,
                            destination_label=destination_label,
                            arrival_time_h=arrival_time_h,
                            parking_duration_h=sampled_parking_h,
                            decision=_pr_decision,
                            selected_station=_pr_station,
                            station_queues=station_queues,
                            station_end_times=station_end_times,
                            station_inventory_by_node=station_inventory_by_node,
                            node_queue_view=node_queue_view,
                            scenario_config=scenario_config,
                            partial_charge_alpha=partial_charge_alpha,
                            outage_active=bool(current_outage_districts)
                            or bool(physical_outage_districts),
                            outage_districts=_pr_outage_set,
                            distance_lookup=distance_lookup,
                            travel_time_lookup=travel_time_lookup,
                            unavailable_districts=(set(current_shed_districts or set())
                                                   | set(current_relay_isolated_districts or set())),
                        )
                        if _pr_payload.get("deferred"):
                            _pr_evt = dict(_pr_payload["deferred_event"])
                            _pr_evt["panic_redirect"] = True
                            _pr_evt["intended_layer"] = _strand_reason
                            deferred_events.append(_pr_evt)
                            trace["deferred_events"] += 1
                        elif _pr_payload.get("stranded"):
                            _pr_evt = dict(_pr_payload["stranded_event"])
                            _pr_evt["panic_redirect"] = True
                            _pr_evt["intended_layer"] = _strand_reason
                            stranded_events.append(_pr_evt)
                            trace["stranded_events"] += 1
                        elif "event" in _pr_payload:
                            
                            # Panic-redirect RESCUED this leg with a real
                            # public charge -> the agent did NOT strand.
                            # Retract the stranded event + counter appended
                            # at the `elif charge_payload["stranded"]` arm
                            # above, so one leg is not counted as BOTH a
                            # failure (stranded) AND a success (public
                            # charge). Identity-checked; no-op if anything
                            # else was appended in between.
                            try:
                                if (stranded_events and stranded_events[-1]
                                        is charge_payload["stranded_event"]):
                                    stranded_events.pop()
                                    trace["stranded_events"] = max(
                                        0, int(trace["stranded_events"]) - 1)
                            except Exception:
                                pass
                            
                            _pr_evt = dict(_pr_payload["event"])
                            _pr_evt["panic_redirect"] = True
                            _pr_evt["intended_layer"] = _strand_reason
                            _record_physical_reroute_trace(trace, _pr_evt)
                            charging_events.append(_pr_evt)
                            trace["charged_energy_kwh"] += float(
                                _pr_payload["event"]["energy_kwh"]
                            )
                            charge_end_time_h = float(
                                _pr_payload["event"]["end_time_h"]
                            )
                            trace["public_charges"] = trace.get("public_charges", 0) + 1
                            _pr_qw = float(
                                _pr_payload["event"].get("queue_wait_h", 0.0)
                            )
                            _pr_ssh = float(
                                _pr_payload["event"].get(
                                    "service_start_time_h", arrival_time_h
                                )
                            )
                            _pr_station_arrival_h = float(
                                _pr_payload["event"].get(
                                    "station_arrival_time_h", arrival_time_h
                                )
                            )
                            if _pr_qw > 0.0:
                                _append_state_segment(
                                    state_segments,
                                    start_time_h=float(_pr_station_arrival_h),
                                    end_time_h=float(_pr_ssh),
                                    state="waiting_for_charger",
                                    district_id=int(
                                        _pr_payload["event"]["district_id"]
                                    ),
                                    node_id=None
                                    if _pr_payload["event"]["node"] is None
                                    else int(_pr_payload["event"]["node"]),
                                    location_label=f"{destination_label}_panic_queue",
                                    soc_start_percent=float(
                                        _pr_payload["event"]["soc_before_charge_percent"]
                                    ),
                                    soc_end_percent=float(
                                        _pr_payload["event"]["soc_before_charge_percent"]
                                    ),
                                    station_id=None
                                    if _pr_payload["event"]["station_id"] is None
                                    else int(_pr_payload["event"]["station_id"]),
                                    layer=str(_pr_payload["event"]["layer"]),
                                    location_kind=str(
                                        _pr_payload["event"]["location_kind"]
                                    ),
                                )
                            _append_state_segment(
                                state_segments,
                                start_time_h=float(_pr_ssh),
                                end_time_h=float(_pr_payload["event"]["end_time_h"]),
                                state="charging",
                                district_id=int(_pr_payload["event"]["district_id"]),
                                node_id=None
                                if _pr_payload["event"]["node"] is None
                                else int(_pr_payload["event"]["node"]),
                                location_label=str(destination_label)
                                + "_panic_redirect",
                                soc_start_percent=float(
                                    _pr_payload["event"]["soc_before_charge_percent"]
                                ),
                                soc_end_percent=float(
                                    _pr_payload["event"]["soc_after_charge_percent"]
                                ),
                                station_id=None
                                if _pr_payload["event"]["station_id"] is None
                                else int(_pr_payload["event"]["station_id"]),
                                layer=str(_pr_payload["event"]["layer"]),
                                location_kind=str(
                                    _pr_payload["event"]["location_kind"]
                                ),
                            )
            else:
                _record_physical_reroute_trace(trace, charge_payload["event"])
                charging_events.append(charge_payload["event"])
                trace["charged_energy_kwh"] += float(charge_payload["event"]["energy_kwh"])
                charge_end_time_h = float(charge_payload["event"]["end_time_h"])
                queue_wait_h = float(charge_payload["event"].get("queue_wait_h", 0.0))
                service_start_time_h = float(charge_payload["event"].get("service_start_time_h", arrival_time_h))
                station_arrival_for_queue_h = float(
                    charge_payload["event"].get("station_arrival_time_h", arrival_time_h)
                )
                if queue_wait_h > 0.0:
                    parking_events.append(
                        {
                            "agent_id": int(agent.agent_id),
                            "day": int(day),
                            "district_id": int(charge_payload["event"]["district_id"]),
                            "node_id": None if charge_payload["event"]["node"] is None else int(charge_payload["event"]["node"]),
                            "location_label": f"{destination_label}_queue",
                            "start_time_h": float(station_arrival_for_queue_h),
                            "end_time_h": float(service_start_time_h),
                        }
                    )
                    _append_state_segment(
                        state_segments,
                        start_time_h=float(station_arrival_for_queue_h),
                        end_time_h=float(service_start_time_h),
                        state="waiting_for_charger",
                        district_id=int(charge_payload["event"]["district_id"]),
                        node_id=None if charge_payload["event"]["node"] is None else int(charge_payload["event"]["node"]),
                        location_label=f"{destination_label}_queue",
                        soc_start_percent=float(charge_payload["event"]["soc_before_charge_percent"]),
                        soc_end_percent=float(charge_payload["event"]["soc_before_charge_percent"]),
                        station_id=None if charge_payload["event"]["station_id"] is None else int(charge_payload["event"]["station_id"]),
                        layer=str(charge_payload["event"]["layer"]),
                        location_kind=str(charge_payload["event"]["location_kind"]),
                    )
                _append_state_segment(
                    state_segments,
                    start_time_h=float(service_start_time_h),
                    end_time_h=float(charge_payload["event"]["end_time_h"]),
                    state="charging",
                    district_id=int(charge_payload["event"]["district_id"]),
                    node_id=None if charge_payload["event"]["node"] is None else int(charge_payload["event"]["node"]),
                    location_label=str(destination_label),
                    soc_start_percent=float(charge_payload["event"]["soc_before_charge_percent"]),
                    soc_end_percent=float(charge_payload["event"]["soc_after_charge_percent"]),
                    station_id=None if charge_payload["event"]["station_id"] is None else int(charge_payload["event"]["station_id"]),
                    layer=str(charge_payload["event"]["layer"]),
                    location_kind=str(charge_payload["event"]["location_kind"]),
                )
                if charge_payload["event"]["location_kind"] == "public":
                    trace["public_charges"] += 1
                elif charge_payload["event"]["location_kind"] == "home":
                    trace["home_charges"] += 1
                elif charge_payload["event"]["location_kind"] == "work":
                    trace["work_charges"] += 1

        if ((causal and not _free_access_day) or get_access(charging_cfg) is not None) and len(charging_events) > events_before_stop:  
            latest_charge = charging_events[-1]
            if latest_charge.get("location_kind") == "public":
                access_start = float(latest_charge["requested_start_time_h"])
                access_end = float(latest_charge["station_arrival_time_h"])
                if access_end > access_start:
                    movement_events.append({
                        "agent_id": int(agent.agent_id), "day": int(day),
                        "origin_district": int(destination_district),
                        "destination_district": int(latest_charge["district_id"]),
                        "origin_node": int(destination_node), "destination_node": int(latest_charge["node"]),
                        "origin_label": str(destination_label), "destination_label": "public_station",
                        "start_time_h": access_start, "end_time_h": access_end,
                        "distance_km": float(latest_charge["reroute_distance_km"]),
                        "travel_time_h": access_end-access_start,
                        "soc_start_percent": float(latest_charge["soc_before_charge_percent"])+float(latest_charge["reroute_soc_drain_percent"]),
                        "soc_end_percent": float(latest_charge["soc_before_charge_percent"]),
                    })
                    _append_state_segment(state_segments,
                        start_time_h=access_start,end_time_h=access_end,state="driving",
                        district_id=int(latest_charge["district_id"]),node_id=int(latest_charge["node"]),
                        location_label="public_station_access",
                        soc_start_percent=float(latest_charge["soc_before_charge_percent"])+float(latest_charge["reroute_soc_drain_percent"]),
                        soc_end_percent=float(latest_charge["soc_before_charge_percent"]))
                next_departure_station = int(latest_charge["station_id"])
                latest_charge["next_activity_x"] = destination_stop.get("x") if leg_idx == len(stops)-2 else stops[leg_idx+2].get("x")
                latest_charge["next_activity_y"] = destination_stop.get("y") if leg_idx == len(stops)-2 else stops[leg_idx+2].get("y")
                latest_charge["exact_road_access"] = True
                if leg_idx == len(stops)-2:
                    return_route_id = None
                    if causal:
                        from types import SimpleNamespace
                        position = scenario_config['_causal_position']
                        return_route_id, return_route = scenario_config['_route_registry'].between(position['node'],destination_node,
                            None if position.get('x') is None else (position['x'],position['y']),
                            None if destination_stop.get('x') is None else (destination_stop['x'],destination_stop['y']))
                        back = SimpleNamespace(distance_km=return_route['distance_km'],travel_time_h=return_route['travel_time_h'])
                    else:
                        back = get_access(charging_cfg).route_from_station(next_departure_station, destination_stop["x"], destination_stop["y"])
                    if not math.isfinite(back.distance_km):
                        raise ValueError("No directed return route from terminal charging site")
                    return_energy = back.distance_km * float(agent.energy_consumption_kwh_100km)/100.
                    if causal:
                        offset=(int(day)-1)*24.
                        return_start_h=float(latest_charge['end_time_h'])
                        return_result=yield DriveRequest(agent,int(day),offset+return_start_h,offset+return_start_h+back.travel_time_h,
                            return_energy,{'agent_id':int(agent.agent_id),'day':int(day),'origin_node':int(latest_charge['node']),
                                'origin_district':int(latest_charge['district_id']),'destination_node':destination_node,
                                'destination_district':destination_district,'distance_km':back.distance_km,
                                'route_id':return_route_id,'reason':'terminal_station_return','soc_start_percent':float(agent.current_soc_percent)})
                        back=SimpleNamespace(distance_km=back.distance_km*return_result['fraction'],travel_time_h=float(return_result['end_h'])-offset-return_start_h)
                        return_energy=float(return_result['energy_kwh'])
                    else:
                        agent.current_soc_percent = max(0.,float(agent.current_soc_percent)-100.*return_energy/float(agent.battery_capacity_kwh))
                    trace["distance_km"] += back.distance_km
                    trace["driving_energy_kwh"] = float(trace.get("driving_energy_kwh",0.)) + return_energy
                    latest_charge["terminal_return_distance_km"] = back.distance_km
                    latest_charge["terminal_return_travel_time_h"] = back.travel_time_h
                    latest_charge["terminal_return_energy_kwh"] = return_energy
                    return_start_h = float(latest_charge["end_time_h"])
                    return_end_h = return_start_h + back.travel_time_h
                    movement_events.append({
                        "agent_id": int(agent.agent_id), "day": int(day),
                        "origin_district": int(latest_charge["district_id"]),
                        "destination_district": int(destination_district),
                        "origin_node": int(latest_charge["node"]), "destination_node": int(destination_node),
                        "departure_time_h": return_start_h, "arrival_time_h": return_end_h,
                        "start_time_h": return_start_h, "end_time_h": return_end_h,
                        "distance_km": back.distance_km, "energy_kwh": return_energy,
                        "reason": "terminal_station_return",
                    })
                    if causal:
                        movement_events[-1]['route_id']=return_route_id
                        scenario_config['_causal_position']=dict(destination_stop)
                    _append_state_segment(state_segments,
                        start_time_h=return_start_h, end_time_h=return_end_h, state="driving",
                        district_id=int(destination_district), node_id=int(destination_node),
                        location_label="terminal_station_return",
                        soc_start_percent=float(agent.current_soc_percent)+100.*return_energy/float(agent.battery_capacity_kwh),
                        soc_end_percent=float(agent.current_soc_percent))
                    charge_end_time_h += back.travel_time_h
                    next_departure_station = None
        if causal:
            charge_end_time_h=max(charge_end_time_h,scenario_config['_causal_runtime'].now-(int(day)-1)*24.)
        parking_start_h = min(24.0, charge_end_time_h)
        parking_end_h = min(24.0, arrival_time_h + sampled_parking_h)
        if causal:
            # in chronological mode the stay ends at its sampled time, also after midnight. The dev11
            # fix drove the remaining legs from the capped 24:00, which sent ~8% of all trips at exactly 24:00
            # (a synchronised departure wave and a 01:00-02:00 load bump). The daily engine's cap is kept.
            parking_end_h=max(arrival_time_h + sampled_parking_h,scenario_config['_causal_runtime'].now-(int(day)-1)*24.)
        if parking_end_h > parking_start_h:
            parking_events.append(
                {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "district_id": int(destination_district),
                    "node_id": int(destination_node),
                    "location_label": str(destination_label),
                    "start_time_h": float(parking_start_h),
                    "end_time_h": float(parking_end_h),
                }
            )
            _append_state_segment(
                state_segments,
                start_time_h=float(parking_start_h),
                end_time_h=float(parking_end_h),
                state="parking",
                district_id=int(destination_district),
                node_id=int(destination_node),
                location_label=str(destination_label),
                soc_start_percent=float(agent.current_soc_percent),
                soc_end_percent=float(agent.current_soc_percent),
            )
        current_time_h = parking_end_h
        # the daily engine ends the chain at midnight and restarts every day at home, so
        # a trip left after midnight is simply dropped. The chronological engine carries the car's
        # real position, so dropping the rest of the chain left cars at work/shop overnight and
        # removed planned RBTS trips. In chronological mode the remaining legs
        # are driven (departing at the capped midnight time or later if the car is still busy).
        if current_time_h >= 24.0 and not causal:
            break

    yield from pause_at(scenario_config, 24.)
    # apply idle depletion at end of day based on total parking hours.
    # Conservative: ignore time spent charging (SOC gaining) or driving (modelled).
    if idle_depletion_pct_per_h > 0.0:
        total_parking_h = sum(
            max(0.0, float(seg.get("end_time_h", 0.0)) - float(seg.get("start_time_h", 0.0)))
            for seg in state_segments
            if str(seg.get("state", "")) == "parking"
        )
        if causal:
            runtime=scenario_config['_causal_runtime'];key=(int(agent.agent_id),int(day))
            span=runtime.now-((int(day)-1)*24.+float(scenario_config.get('_causal_day_start_h',0.)))
            moving=sum(float(m['absolute_end_h'])-float(m['absolute_start_h'])for m in runtime.movements_by_agent_day[key])
            charging=sum(float(s['absolute_end_h'])-float(s['absolute_start_h'])for s in runtime.service_segments_by_agent_day[key])
            total_parking_h=max(0.,span-moving-charging)
            trace['actual_idle_duration_h']=total_parking_h
        idle_loss_pp = idle_depletion_pct_per_h * total_parking_h
        pre_clamp_soc_idle = float(agent.current_soc_percent) - idle_loss_pp
        new_soc = max(0.0, pre_clamp_soc_idle)
        trace["idle_depletion_pp"] = (min(float(idle_loss_pp),max(0.,float(pre_clamp_soc_idle)+float(idle_loss_pp))) if causal else float(idle_loss_pp))
        agent.current_soc_percent = new_soc
        if causal:
            scenario_config['_causal_runtime'].battery_adjustments.append({
                'agent_id':int(agent.agent_id),'day':int(day),'absolute_time_h':float(scenario_config['_causal_runtime'].now),
                'reason':'configured_idle_depletion_at_generation_day_end',
                'soc_before_percent':float(pre_clamp_soc_idle)+float(idle_loss_pp),
                'soc_after_percent':float(new_soc),
                'energy_removed_kwh':max(0.,float(pre_clamp_soc_idle)+float(idle_loss_pp)-float(new_soc))*float(agent.battery_capacity_kwh)/100.,'idle_depletion_pp':float(trace['idle_depletion_pp'])})
        if new_soc < trace["min_soc_percent_during_day"]:
            trace["min_soc_percent_during_day"] = float(new_soc)
        _crit_floor_idle = float(scenario_config.get("charging_parameters", {})
                                  .get("stranded_soc_floor_percent",
                                       scenario_config.get("charging_parameters_override", {})
                                       .get("stranded_soc_floor_percent", 5.0)))
        if pre_clamp_soc_idle < _crit_floor_idle and not trace["critical_state_reached_today"]:
            _reason_idle = "battery_depleted_idle" if pre_clamp_soc_idle <= 0.0 else "battery_critical_idle"
            stranded_events.append(
                {
                    "agent_id": int(agent.agent_id),
                    "day": int(day),
                    "time_h": 24.0,
                    "district_id": int(initial_district),
                    "node_id": int(initial_node),
                    "location_label": "idle_end_of_day",
                    "reason": _reason_idle,
                    "soc_percent": float(new_soc),
                }
            )
            trace["stranded_events"] += 1
            trace["battery_depleted_events"] += 1
            trace["critical_state_reached_today"] = 1

    trace["end_soc_percent"] = float(agent.current_soc_percent)
    agent_timestep_states = (
        _materialize_agent_timestep_states(
            agent_id=int(agent.agent_id),
            day=int(day),
            day_type=str(day_type),
            time_step_minutes=int(time_step_minutes),
            state_segments=state_segments,
            outage_config=scenario_config["outage"],
            fallback_district=int(initial_district),
            fallback_node=int(initial_node),
            fallback_label=str(initial_label),
            fallback_soc_percent=float(agent.current_soc_percent),
        )
        if emit_timestep_states and not causal
        else []
    )
    return {
        "trace": trace,
        "movement_events": movement_events,
        "parking_events": parking_events,
        "charging_events": charging_events,
        "stranded_events": stranded_events,
        "deferred_events": deferred_events,
        "recovery_actions": recovery_actions,
        "agent_timestep_states": agent_timestep_states,
        "state_segments": state_segments,
    }

def _chain_to_stops(chain_type: str) -> list[str]:
    tokens = [token.strip() for token in str(chain_type).split("-") if token.strip()]
    if not tokens:
        raise ValueError("Trip chain must contain at least one token.")
    stops = [tokens[0][0]]
    for token in tokens:
        if len(token) != 2:
            raise ValueError(f"Invalid chain token: {token}")
        stops.append(token[1])
    return stops

def _select_station_node(
    agent: EVAgentState,
    current_node: int,
    graph: nx.DiGraph,
    node_queue_view: dict[int, StationQueue],
    outage_districts: set[int],
    saturation_aware: bool = False,
    excluded_nodes: set[int] | None = None,
    allowed_districts: set[int] | None = None,
) -> int | None:
    agent_view = {
        "current_soc_percent": float(agent.current_soc_percent),
        "battery_capacity_kwh": float(agent.battery_capacity_kwh),
        "energy_consumption_kwh_100km": float(agent.energy_consumption_kwh_100km),
    }
    if outage_districts:
        return select_station_outage(
            agent=agent_view,
            current_node=current_node,
            graph=graph,
            station_queues=node_queue_view,
            outage_districts=outage_districts,
            saturation_aware=saturation_aware,
            excluded_nodes=excluded_nodes,
            allowed_districts=allowed_districts,
        )
    return select_station_normal(
        agent=agent_view,
        current_node=current_node,
        graph=graph,
        station_queues=node_queue_view,
        saturation_aware=saturation_aware,
        excluded_nodes=excluded_nodes,
        allowed_districts=allowed_districts,
    )


def _nearest_station_node_any_range(graph, node_queue_view, current_node, outage_districts, excluded_nodes):
    """Nearest charger by travel time regardless of the battery's range (outage districts excluded)."""
    far = {"current_soc_percent": 100.0, "battery_capacity_kwh": 1.0e9, "energy_consumption_kwh_100km": 1.0}
    if outage_districts:
        return select_station_outage(agent=far, current_node=current_node, graph=graph, station_queues=node_queue_view,
                                     outage_districts=outage_districts, saturation_aware=False,
                                     excluded_nodes=(excluded_nodes or None), allowed_districts=None)
    return select_station_normal(agent=far, current_node=current_node, graph=graph, station_queues=node_queue_view,
                                 saturation_aware=False, excluded_nodes=(excluded_nodes or None), allowed_districts=None)


def _evcar_queue_pressure(
    node_queue_view: dict[int, StationQueue],
    candidate_districts: set[int] | None,
) -> float:
    district_filter = None if candidate_districts is None else {int(d) for d in candidate_districts}
    pressures = []
    for queue in node_queue_view.values():
        district_id = getattr(queue, "district_id", None)
        if district_filter is not None and district_id is not None and int(district_id) not in district_filter:
            continue
        current = float(getattr(queue, "current_queue_length", 0.0))
        chargers = max(1.0, float(getattr(queue, "num_chargers", 1.0)))
        pressures.append(min(1.0, current / chargers))
    if not pressures:
        return 0.0
    return float(max(pressures))


def _build_per_district_state(
    node_queue_view: dict[int, StationQueue],
    current_outage_districts,
    current_shed_districts,
    current_relay_isolated_districts,
    prev_qos: dict | None = None,
) -> dict[int, dict]:
    """Construct the per-district observation dict consumed by the v2 bridge.

    The simulator computes queue/charger occupancy at agent decision time
    locally in `node_queue_view`; we collapse it into a per-district scalar
    (max queue / chargers). The grid-stress fields (UF / TLR / NVD / r_conn)
    are not available locally at the agent-day level — we approximate them
    by tagging outage / shed / relay-isolated districts with a stress flag,
    which is sufficient for the v2 controllers' if-then / fuzzy / market
    logic to differentiate among districts.
    """
    per: dict[int, dict] = {}
    for d in range(1, 7):
        per[d] = {
            "queue_pressure": 0.0,
            "r_conn": 1.0,
            "mean_wait_h": 0.0,
            "utilization_factor": 0.7,
            "line_loading": 0.7,
            "voltage_deviation": 0.005,
        }
    # X.26 OBSERVATION FIX: the controller
    # grid-stress (adaptive_fuzzy s_value) reads utilization_factor from
    # the prev-day DISTRICT-MEAN uf, which dilutes a single saturated
    # node (own uf~5) across many idle nodes -> s_value~0 -> the DA's
    # high-SoC defer never engages and RA's inverse-grid-stress never
    # steers away (CONCERNS_AUDIT X.26). Track the LIVE WORST-STATION
    # uncapped utilization (same node_queue_view source as
    # queue_pressure) so the controller sees the real node-level overload.
    _live_worst_util: dict[int, float] = {}
    for queue in node_queue_view.values():
        d = getattr(queue, "district_id", None)
        if d is None:
            continue
        d_i = int(d)
        if d_i not in per:
            continue
        current = float(getattr(queue, "current_queue_length", 0.0))
        chargers = max(1.0, float(getattr(queue, "num_chargers", 1.0)))
        per[d_i]["queue_pressure"] = max(
            per[d_i]["queue_pressure"], min(1.0, current / chargers)
        )
        # uncapped (>1 possible) worst-station saturation for stress
        _live_worst_util[d_i] = max(
            _live_worst_util.get(d_i, 0.0), current / chargers
        )
    
    # Feed the controllers the PREVIOUS day's MEASURED per-district
    # grid state (utilisation / line loading / voltage deviation /
    # reliability) instead of hardcoded constants. This is standard
    # feedback control: day-N power flow can only be solved after
    # day-N agent decisions, so the controller acts on the most recent
    # available measurement (day N-1). Day 1 / no history -> nominal
    # defaults above. Outage/shed/relay membership is still applied
    # below as an ADDITIONAL stress signal (max of measured vs stamped),
    # so a known-dead district reads stressed even if its last
    # measurement predates the event.
    if prev_qos:
        for d in range(1, 7):
            q = prev_qos.get(d) or prev_qos.get(str(d))
            if not q:
                continue
            per[d]["utilization_factor"] = float(q.get("uf", per[d]["utilization_factor"]))
            per[d]["line_loading"] = float(q.get("tlr", per[d]["line_loading"]))
            per[d]["voltage_deviation"] = float(q.get("nvd", per[d]["voltage_deviation"]))
            per[d]["r_conn"] = float(q.get("r_conn", per[d]["r_conn"]))
            per[d]["mean_wait_h"] = float(q.get("wt_h", per[d]["mean_wait_h"]))
    
    outage_set = set()
    for src in (current_outage_districts, current_shed_districts,
                current_relay_isolated_districts):
        if not src:
            continue
        outage_set |= {int(x) for x in src}
    for d in outage_set:
        if d in per:
            # max(measured, stamped) so membership never lowers a
            # genuinely-high measured stress, and a freshly-dead
            # district still reads stressed.
            per[d]["utilization_factor"] = max(per[d]["utilization_factor"], 1.25)
            per[d]["line_loading"] = max(per[d]["line_loading"], 1.18)
            per[d]["voltage_deviation"] = max(per[d]["voltage_deviation"], 0.045)
            per[d]["r_conn"] = min(per[d]["r_conn"], 0.55)
            per[d]["mean_wait_h"] = max(per[d]["mean_wait_h"], 0.8)
    # X.26: lift utilization_factor to the LIVE worst-station saturation
    # (uncapped) so a single jammed node raises the controller s_value
    # even when the prev-day district-mean uf is diluted to ~0. Applied
    # last so neither prev-day mean nor outage-stamp can lower it.
    for d in range(1, 7):
        if d in per:
            per[d]["utilization_factor"] = max(
                float(per[d]["utilization_factor"]),
                float(_live_worst_util.get(d, 0.0)),
            )
    return per


def _choose_station_on_node(
    selected_node: int | None,
    station_inventory_by_node: dict[int, list[dict]],
    station_queues: dict[int, StationQueue],
    station_end_times: dict[int, list[float]],
    current_time_h: float,
) -> dict | None:
    if selected_node is None:
        return None
    candidates = station_inventory_by_node.get(int(selected_node), [])
    if not candidates:
        return None
    ranked = []
    for station in candidates:
        station_id = int(station["station_id"])
        reservations = _unexpired_station_reservations(
            station_end_times[station_id], float(current_time_h)
        )
        active = _active_station_reservations(reservations, float(current_time_h))
        active_end_times = sorted(float(end_time) for _start_time, end_time in active)
        station_end_times[station_id] = reservations
        if not getattr(station_queues[station_id], '_causal_managed', False):
            station_queues[station_id].current_queue_length = len(active)
        predicted_start_time_h = (
            float(current_time_h)
            if len(active) < int(station["num_chargers"])
            else float(min(active_end_times))
        )
        predicted_wait_h = max(0.0, predicted_start_time_h - float(current_time_h))
        live_occupancy = float(len(active)) / max(1.0, float(station["num_chargers"]))
        cumulative_load = (
            float(len(station_queues[station_id].arrival_times_h))
            / max(1.0, float(station["num_chargers"]))
        )
        ranked.append(
            (
                predicted_wait_h,
                live_occupancy,
                cumulative_load,
                -int(station["num_chargers"]),
                -float(station["power_kw"]),
                int(station_id),
            )
        )
    best_station_id = min(ranked)[5]
    return next(station for station in candidates if int(station["station_id"]) == best_station_id)

def _compute_outage_lead_h(scenario_config: dict, day: int, hour_in_day: float) -> float | None:
    """Helper: hours until announced outage starts (None = no announce / already active / already past)."""
    outage_cfg = scenario_config.get("outage") or {}
    if not outage_cfg.get("enabled", False):
        return None
    lead_cfg = (scenario_config.get("outage_behaviour") or {}).get("awareness_lead_h", 0.0)
    if float(lead_cfg) <= 0.0:
        return None
    start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
    now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
    remaining = start_abs_h - now_abs_h
    if remaining <= 0.0 or remaining > float(lead_cfg):
        return None
    return float(remaining)

def _is_in_rebound_window(scenario_config: dict, day: int, hour_in_day: float) -> bool:
    """Legacy alias: equivalent to is_in_elevated_window.

    Kept for backward-compat with code paths that read it; new code
    should use is_in_elevated_window."""
    return is_in_elevated_window(scenario_config, day, hour_in_day)

def is_in_partial_charging_window(scenario_config: dict, day: int, hour_in_day: float) -> bool:
    """Returns True iff partial-charging is currently
    enforced for the requested time, given the scenario's `partial_charging`
    block. Active starts at outage_start + awareness_lag_h (default 1 h to
    match the DSO communication lag). Active ends at either outage end
    (`active_window: 'outage'`) or elevated-window end (`active_window:
    'elevated'`). Partial-charging is OFF outside this window.
    """
    pc = scenario_config.get("partial_charging") or {}
    if not bool(pc.get("enabled", False)):
        return False
    outage_cfg = scenario_config.get("outage") or {}
    if not outage_cfg.get("enabled", False):
        return False
    duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    if duration_h <= 0.0:
        return False
    awareness_lag_h = float(pc.get("awareness_lag_h", 1.0))
    start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
    active_start = start_abs_h + awareness_lag_h
    window_type = str(pc.get("active_window", "outage")).lower()
    if window_type == "outage":
        active_end = start_abs_h + duration_h
    elif window_type == "elevated":
        bc = scenario_config.get("outage_behaviour") or {}
        if duration_h < 24.0:
            mult = float(bc.get("elevated_window_multiplier_below_24h", 1.5))
        elif duration_h <= 48.0:
            mult = float(bc.get("elevated_window_multiplier_24_48h", 1.7))
        else:
            mult = float(bc.get("elevated_window_multiplier_above_48h", 2.0))
        active_end = start_abs_h + duration_h + mult * duration_h
    else:
        return False
    now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
    return active_start <= now_abs_h < active_end

def apply_fractional_target_cap(
    target_soc_percent: float,
    current_soc_percent: float,
    fraction: float,
) -> float:
    """Apply a partial-charging fraction to the already chosen target.

    The operational response study partial charging and EVCAR district service control both use this
    same target-delta operation. The target passed in here is the inherited
    simulator target after layer choice and fast-charger target caps.
    """
    cap_fraction = max(0.0, min(1.0, float(fraction)))
    requested_delta = max(0.0, float(target_soc_percent) - float(current_soc_percent))
    return float(current_soc_percent) + cap_fraction * requested_delta


def apply_partial_charging_cap(
    target_soc_percent: float,
    current_soc_percent: float,
    scenario_config: dict,
    day: int,
    hour_in_day: float,
) -> float:
    """Deliver only `cap_percent` percent of the
    requested top-up energy. The "request" is defined as the agent's
    natural target minus current SoC: e.g. an agent at 30 % wanting to
    reach 90 % has a 60-pp request; with cap_percent=50 the partial
    target is 30 + 0.50 * 60 = 60 %. With cap_percent=30 it is 48 %.

    Applied at every target_soc_percent assignment site (overnight
    branch, L1_home, L2_work, L0_safety, L3_public) inside _execute_charge.
    Outside the partial-charging window, returns the original target
    untouched.
    """
    pc = scenario_config.get("partial_charging") or {}
    if not bool(pc.get("enabled", False)):
        return target_soc_percent
    if not is_in_partial_charging_window(scenario_config, int(day), float(hour_in_day)):
        return target_soc_percent
    fraction = float(pc.get("cap_percent", 100.0)) / 100.0
    return apply_fractional_target_cap(target_soc_percent, current_soc_percent, fraction)

def _elevated_window_multiplier(duration_h: float, behaviour_cfg: dict) -> float:
    """Return the configured multiplier for the post-outage response duration."""
    if duration_h < 24.0:
        return float(behaviour_cfg.get("elevated_window_multiplier_below_24h", 1.5))
    if duration_h <= 48.0:
        return float(behaviour_cfg.get("elevated_window_multiplier_24_48h", 1.7))
    return float(behaviour_cfg.get("elevated_window_multiplier_above_48h", 2.0))

def is_in_elevated_window(scenario_config: dict, day: int, hour_in_day: float) -> bool:
    """Unified elevated-outage-window gate.

    Window:
      [outage_start + delay,
       outage_start + outage_duration + multiplier * outage_duration]

    where delay defaults to 3 h and multiplier is duration-dependent
    (1.5 / 1.7 / 2.0 for short / mid / long outages).

    Returns True iff the requested time falls inside this window.
    """
    outage_cfg = scenario_config.get("outage") or {}
    if not outage_cfg.get("enabled", False):
        return False
    behaviour_cfg = scenario_config.get("outage_behaviour") or {}
    delay_h = float(behaviour_cfg.get("elevated_window_delay_h", 3.0))
    duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    if duration_h <= 0.0:
        return False
    multiplier = _elevated_window_multiplier(duration_h, behaviour_cfg)
    start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
    elev_start = start_abs_h + delay_h
    elev_end = start_abs_h + duration_h + multiplier * duration_h
    now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
    return elev_start <= now_abs_h <= elev_end

def is_outage_active_with_awareness_delay(scenario_config: dict, day: int, hour_in_day: float) -> bool:
    """Outage as PERCEIVED by the agent.

    The agent learns about the outage `awareness_delay_after_outage_start_h`
    hours AFTER it actually begins (DSO communication lag for unannounced
    outages, ). Before the delay elapses, the outage is
    physically active but the agent does not adjust behaviour.
    """
    outage_cfg = scenario_config.get("outage") or {}
    if not outage_cfg.get("enabled", False):
        return False
    behaviour_cfg = scenario_config.get("outage_behaviour") or {}
    delay_h = float(behaviour_cfg.get("awareness_delay_after_outage_start_h", 0.0))
    start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
    duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
    end_abs_h = start_abs_h + duration_h
    now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
    return (start_abs_h + delay_h) <= now_abs_h <= end_abs_h

def perceived_outage_districts_at(scenario_config: dict, day: int, hour_in_day: float) -> set[int]:
    """Districts the agent BELIEVES are outaged at this moment.

    Honours the awareness-delay window: returns the empty set during the
    DSO-communication lag period even though the physical outage is active.
    After the lag elapses (and through outage end), returns the full
    configured outage_districts set. Use this in BEHAVIOURAL paths
    (trip-chain adaptation, panic, station search candidate filtering).
    Use the physical ``outage_districts_at`` for power-availability gating
    (chargers physically dead).
    """
    if not is_outage_active_with_awareness_delay(scenario_config, day, hour_in_day):
        return set()
    outage_cfg = scenario_config.get("outage") or {}
    return {int(d) for d in outage_cfg.get("outage_districts", [])}

def _trip_adaptation_outage_districts(scenario_config: dict, day: int, hour_in_day: float) -> set[int]:
    """Outage districts known to the driver when the day plan is sampled.

    For unannounced outages this must not look ahead to outages that happen
    later in the same day. If a scenario explicitly configures an announcement
    lead time, allow adaptation only inside that lead window.
    """
    perceived = perceived_outage_districts_at(scenario_config, day, hour_in_day)
    if perceived:
        return perceived
    if _compute_outage_lead_h(scenario_config, day, hour_in_day) is None:
        return set()
    outage_cfg = scenario_config.get("outage") or {}
    return {int(d) for d in outage_cfg.get("outage_districts", [])}

def effective_queue_wait_max_h(
    scenario_config: dict,
    day: int,
    hour_in_day: float,
    charging_cfg: dict,
    soc_percent: float | None = None,
    *,
    agent_id: int | None = None,
    master_seed: int | None = None,
) -> float:
    """Phase-conditional queue-wait limit .

    Inside elevated window: `queue_wait_max_h_outage` (default 1.5 h).
    Outside: `queue_wait_max_h` (default 0.25 h).

    Also supports ``policy="soc_specific_stochastic"``: each agent at each
    charging decision draws their personal wait tolerance uniformly from the
    band corresponding to
    their current SOC. Defaults: critical (SOC<=20) U(2.0,3.0); low
    (SOC<=40) U(1.5,2.0); medium (SOC<=70) U(0.5,1.0); high (SOC>70)
    U(0.0,0.5). During the elevated outage window the draw is multiplied
    by 1.5 (people accept longer waits when alternatives are scarce).
    """
    if not _outage_behaviour_applies(scenario_config):  # a non-responding driver keeps normal-operation patience
        scenario_config = _no_outage_view(scenario_config)
    policy = str(charging_cfg.get("queue_wait_policy", "phase")).strip().lower()
    if policy in {"free", "uncapped"}:
        return float(charging_cfg.get("queue_wait_free_h", 24.0))
    if policy in {"constant", "constant_15", "constant_normal"}:
        return float(charging_cfg.get("queue_wait_constant_h", charging_cfg.get("queue_wait_max_h", 0.25)))
    if policy in {"constant_90", "constant_outage"}:
        return float(charging_cfg.get("queue_wait_constant_h", charging_cfg.get("queue_wait_max_h_outage", 1.5)))
    if policy == "soc_specific_stochastic" and soc_percent is not None:
        # OUTAGE-CONDITIONAL by design: stochastic SoC bands fire ONLY
        # inside the elevated window. When queue_wait_smooth_decay is
        # True, the cap then ramps linearly back to queue_wait_max_h over
        # queue_wait_decay_h after elev_end, removing the step-down cliff.
        normal_h = float(charging_cfg.get("queue_wait_max_h", 0.25))
        in_elev = is_in_elevated_window(scenario_config, day, hour_in_day)
        smooth_decay = bool(charging_cfg.get("queue_wait_smooth_decay", False))
        decay_frac = 0.0
        in_decay = False
        if smooth_decay and not in_elev:
            outage_cfg = scenario_config.get("outage") or {}
            if outage_cfg.get("enabled", False):
                duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
                if duration_h > 0.0:
                    behaviour_cfg = scenario_config.get("outage_behaviour") or {}
                    start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
                    elev_end = start_abs_h + duration_h + _elevated_window_multiplier(duration_h, behaviour_cfg) * duration_h
                    now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
                    decay_h = max(1e-9, float(charging_cfg.get("queue_wait_decay_h", 24.0)))
                    if elev_end < now_abs_h <= elev_end + decay_h:
                        in_decay = True
                        decay_frac = (now_abs_h - elev_end) / decay_h
        # 2026-05-14 post-elev cap release: when `queue_wait_post_elev_low_soc_persist`
        # is True, low-SoC agents keep the SoC-dependent cap forever (not just during
        # elev/decay). This addresses the observation that some agents had intent to
        # wait longer than 0.25 h even after the elev window ended.
        post_elev_persist = bool(
            charging_cfg.get("queue_wait_post_elev_low_soc_persist", False)
        )
        bands = (charging_cfg.get("queue_wait_soc_bands_stochastic")
                 or charging_cfg.get("queue_wait_soc_bands") or {})
        crit_max = float(bands.get("critical_max_soc_percent", 20.0))
        low_max = float(bands.get("low_max_soc_percent", 40.0))
        med_max = float(bands.get("medium_max_soc_percent", 70.0))
        soc = float(soc_percent)
        # Switch, default off: battery-dependent patience in normal operation. With
        # charging.queue_wait_normal_soc_bands set, the fixed normal cap becomes a deterministic SoC band
        # (no random draw, so runs without the switch are unchanged).
        _nb = charging_cfg.get("queue_wait_normal_soc_bands") or {}
        def _normal_cap():
            if not _nb:
                return normal_h
            if soc <= float(_nb.get("critical_max_soc_percent", 20.0)):
                return max(normal_h, float(_nb.get("critical_wait_h", 1.0)))
            if soc <= float(_nb.get("low_max_soc_percent", 40.0)):
                return max(normal_h, float(_nb.get("low_wait_h", 0.5)))
            return normal_h
        
        # Normal scenarios (no outage at all): hard 0.25 h cap for the
        # WHOLE simulation. Outage scenarios: hard 0.25 h cap for all
        # time BEFORE the elevated window (incl. all pre-outage). The
        # SoC stochastic bands fire ONLY inside the elevated window;
        # post_elev_persist may only apply genuinely AFTER elev_end.
        _ocfg = scenario_config.get("outage") or {}
        if not _ocfg.get("enabled", False):
            return _normal_cap()
        _bcfg = scenario_config.get("outage_behaviour") or {}
        _dur = float(_ocfg.get("outage_duration_h", 0.0))
        if _dur <= 0.0:
            return _normal_cap()
        _start_abs = (int(_ocfg["injection_day"]) - 1) * 24.0 + float(_ocfg["outage_start_hour"])
        _delay = float(_bcfg.get("elevated_window_delay_h", 3.0))
        _elev_start = _start_abs + _delay
        _elev_end = _start_abs + _dur + _elevated_window_multiplier(_dur, _bcfg) * _dur
        _now_abs = (int(day) - 1) * 24.0 + float(hour_in_day)
        if _now_abs < _elev_start:        # pre-outage / before elevated -> hard cap
            return _normal_cap()
        post_elev_active = (
            post_elev_persist
            and (_now_abs > _elev_end)     # only GENUINELY after the elevated window
            and not in_elev
            and not in_decay
            and soc <= med_max
        )
        if not in_elev and not in_decay and not post_elev_active:
            return _normal_cap()
        
        crit_lo, crit_hi = bands.get("critical_wait_h_range", [2.0, 3.0])
        low_lo,  low_hi  = bands.get("low_wait_h_range",      [1.5, 2.0])
        med_lo,  med_hi  = bands.get("medium_wait_h_range",   [0.5, 1.0])
        high_lo, high_hi = bands.get("high_wait_h_range",     [0.0, 0.5])
        if soc <= crit_max:
            lo, hi = float(crit_lo), float(crit_hi)
        elif soc <= low_max:
            lo, hi = float(low_lo), float(low_hi)
        elif soc <= med_max:
            lo, hi = float(med_lo), float(med_hi)
        else:
            lo, hi = float(high_lo), float(high_hi)
        # Deterministic per-(agent, day, hour) RNG so the policy is
        # reproducible across seeds and re-runs.
        master = int(master_seed) if master_seed is not None else int(scenario_config.get("seed", 0))
        aid = int(agent_id) if agent_id is not None else 0
        bin_idx = int(round(float(hour_in_day) * 4.0))
        key = (master * 100003 + aid * 911 + int(day) * 7919 + bin_idx) & 0x7FFFFFFF
        rng = np.random.default_rng(key)
        band_draw = float(rng.uniform(lo, hi)) * 1.5
        if in_elev:
            return band_draw
        if post_elev_active:
            # SoC-low agents keep their stochastic band cap indefinitely; no decay
            # back to 0.25 h until SoC rises above med_max.
            return band_draw
        return band_draw * (1.0 - decay_frac) + normal_h * decay_frac
    if policy in {"phase_decay", "smooth_phase"}:
        normal_h = float(charging_cfg.get("queue_wait_max_h", 0.25))
        outage_h = float(charging_cfg.get("queue_wait_max_h_outage", 1.5))
        outage_cfg = scenario_config.get("outage") or {}
        behaviour_cfg = scenario_config.get("outage_behaviour") or {}
        if not outage_cfg.get("enabled", False):
            return normal_h
        duration_h = float(outage_cfg.get("outage_duration_h", 0.0))
        if duration_h <= 0.0:
            return normal_h
        delay_h = float(behaviour_cfg.get("elevated_window_delay_h", 3.0))
        start_abs_h = (int(outage_cfg["injection_day"]) - 1) * 24.0 + float(outage_cfg["outage_start_hour"])
        elev_start = start_abs_h + delay_h
        elev_end = start_abs_h + duration_h + _elevated_window_multiplier(duration_h, behaviour_cfg) * duration_h
        now_abs_h = (int(day) - 1) * 24.0 + float(hour_in_day)
        if elev_start <= now_abs_h <= elev_end:
            return outage_h
        decay_h = max(1e-9, float(charging_cfg.get("queue_wait_decay_h", 24.0)))
        if elev_end < now_abs_h <= elev_end + decay_h:
            frac = (now_abs_h - elev_end) / decay_h
            return outage_h + frac * (normal_h - outage_h)
        return normal_h
    if policy in {"soc", "soc_specific", "soc_adaptive"}:
        soc = 100.0 if soc_percent is None else float(soc_percent)
        bands = charging_cfg.get("queue_wait_soc_bands") or {}
        critical_max = float(bands.get("critical_max_soc_percent", 20.0))
        low_max = float(bands.get("low_max_soc_percent", 40.0))
        medium_max = float(bands.get("medium_max_soc_percent", 70.0))
        if soc <= critical_max:
            return float(bands.get("critical_wait_h", charging_cfg.get("queue_wait_max_h_outage", 1.5)))
        if soc <= low_max:
            return float(bands.get("low_wait_h", 1.0))
        if soc <= medium_max:
            return float(bands.get("medium_wait_h", 0.5))
        return float(bands.get("high_wait_h", charging_cfg.get("queue_wait_max_h", 0.25)))
    if is_in_elevated_window(scenario_config, day, hour_in_day):
        return float(charging_cfg.get("queue_wait_max_h_outage", 1.5))
    return float(charging_cfg.get("queue_wait_max_h", 0.25))

def effective_secondary_search_max_retries(scenario_config: dict, day: int,
                                              hour_in_day: float, station_cfg: dict,
                                              l0_active: bool = False,
                                              stranding_imminent: bool = False) -> int:
    """Phase-conditional secondary-search retry cap .

    Inside elevated window OR L0 active OR stranding imminent (= URGENT):
    cap of `elevated_window_max_retries` (X.32: default raised 4 -> 10 so
    an urgent agent doing the network-wide open-search has enough tries
    to actually land a free port). Non-urgent stays 2 (realistic: a
    non-urgent driver does NOT exhaustively search — they wait, per the
    user's familiar-first/then-wait logic).
    """
    if ((is_in_elevated_window(scenario_config, day, hour_in_day) and _outage_behaviour_applies(scenario_config))  # dev40-B1 gate
            or l0_active or stranding_imminent):
        return int(station_cfg.get("elevated_window_max_retries", 10))
    return int(station_cfg.get("secondary_search_max_retries", 2))

def _outage_behaviour_applies(scenario_config: dict) -> bool:
    """Whether this driver shows the published outage behaviours (always True under the uniform model)."""
    return _outage_response.behaviour_applies(scenario_config)

def _no_outage_view(scenario_config: dict) -> dict:
    """The scenario as a driver who does not respond perceives it: behaviour as in normal operation."""
    return {**scenario_config, "outage": {**(scenario_config.get("outage") or {}), "enabled": False}}

def _normalize_public_cost(tariff_eur_per_kwh: float, charging_cfg: dict) -> float:
    minimum = float(charging_cfg["public_cost_normalization"]["min_eur_per_kwh"])
    maximum = float(charging_cfg["public_cost_normalization"]["max_eur_per_kwh"])
    if maximum <= minimum:
        raise ValueError("public_cost_normalization max must exceed min.")
    return min(1.0, max(0.0, (float(tariff_eur_per_kwh) - minimum) / (maximum - minimum)))

def _dynamic_pricing_multiplier(hour_in_day: float, pricing_cfg: dict | None) -> float:
    """Time-of-day tariff multiplier.

    Returns 1.0 when pricing is disabled. Otherwise piecewise-constant:
      peak_hours  -> peak_multiplier   (e.g. 17:00-20:00 -> 1.35)
      offpeak     -> offpeak_multiplier (e.g. 00:00-06:00 -> 0.75)
      other       -> 1.0

    Default example values should be replaced with local tariff calibration
    before policy analysis.
    """
    if not pricing_cfg or not bool(pricing_cfg.get("enabled", False)):
        return 1.0
    h = float(hour_in_day) % 24.0
    peak = pricing_cfg.get("peak_hours") or [17.0, 20.0]
    if float(peak[0]) <= h < float(peak[1]):
        return float(pricing_cfg.get("peak_multiplier", 1.35))
    offpeak = pricing_cfg.get("offpeak_hours") or [0.0, 6.0]
    if float(offpeak[0]) <= h < float(offpeak[1]):
        return float(pricing_cfg.get("offpeak_multiplier", 0.75))
    return 1.0


def _normalise_station_reservation(reservation) -> tuple[float, float] | None:
    # Fast path: already a (float, float) tuple (the common case — writers store
    # tuples). Avoids isinstance/float() overhead in the hot path.
    if reservation.__class__ is tuple and len(reservation) == 2:
        start_h, end_h = reservation
        if start_h.__class__ is float and end_h.__class__ is float:
            return (start_h, end_h) if end_h > start_h else None
    if isinstance(reservation, (tuple, list)) and len(reservation) >= 2:
        start_h = float(reservation[0])
        end_h = float(reservation[1])
    else:
        start_h = 0.0
        end_h = float(reservation)
    if end_h <= start_h:
        return None
    return (start_h, end_h)


def _unexpired_station_reservations(reservations, current_time_h: float) -> list[tuple[float, float]]:
    # Filter only — sort invariant is maintained by writers (every callsite writes
    # back with sorted(...) before the next read). The previous implementation
    # re-sorted on every read which dominated the hot path.
    if not reservations:
        return []
    current = float(current_time_h)
    out: list[tuple[float, float]] = []
    for reservation in reservations:
        parsed = _normalise_station_reservation(reservation)
        if parsed is None:
            continue
        if parsed[1] > current:
            out.append(parsed)
    return out


def _active_station_reservations(reservations, current_time_h: float) -> list[tuple[float, float]]:
    # Caller invariant: `reservations` is already the unexpired+sorted list.
    # Previously this re-called _unexpired_station_reservations, paying the
    # filter + sort cost twice per access.
    current = float(current_time_h)
    return [r for r in reservations if r[0] <= current < r[1]]


def _execute_charge(*args, **kwargs):
    return drain_legacy(_execute_charge_steps(*args, **kwargs))



def _public_power_kw(agent, station: dict, charging_cfg: dict) -> float:
    """Return the effective power for a public charging session.

    By default the vehicle's DC limit caps the session. With
    charging_parameters.public_ac_onboard_cap enabled, an AC session instead
    uses the onboard AC limit, after the station and control limits. A charger
    is classified as AC from its registry art/type or class; without that
    information, a rating of at most 22 kW is treated as AC. With the setting
    disabled, the default DC-limit rule also applies at those chargers.
    """
    station_kw = float(station["power_kw"])
    if bool(charging_cfg.get("public_ac_onboard_cap", False)):
        kind = str(station.get("art", station.get("charger_type", ""))).upper()
        cls = str(station.get("charger_class", "")).upper()
        is_ac = kind.startswith("AC") or "AC" in cls.split("_") or (not kind and not cls and station_kw <= 22.0)
        if is_ac:
            return min(float(agent.max_charge_power_ac_kw), station_kw)
    return min(float(agent.max_charge_power_dc_kw), station_kw)

def _execute_charge_steps(
    agent: EVAgentState,
    destination_label: str,
    arrival_time_h: float,
    parking_duration_h: float,
    decision: dict,
    selected_station: dict | None,
    station_queues: dict[int, StationQueue],
    station_end_times: dict[int, list[float]],
    station_inventory_by_node: dict[int, list[dict]],
    node_queue_view: dict[int, StationQueue],
    scenario_config: dict,
    partial_charge_alpha: float,
    outage_active: bool,
    outage_districts: set[int] | None = None,
    distance_lookup: dict[tuple[int, int], float] | None = None,
    travel_time_lookup: dict[tuple[int, int], float] | None = None,
    unavailable_districts: set[int] | None = None,
) -> dict:
    causal = bool(scenario_config.get('_causal_enabled'))
    _free_access = causal and str((scenario_config.get('charging_parameters') or {}).get('causal_access_mode','physical')).lower()=='free'  
    if causal:
        deadline=float(arrival_time_h)+float(parking_duration_h)
        arrival_time_h=max(float(arrival_time_h),scenario_config['_causal_runtime'].now-(int(scenario_config['_current_day'])-1)*24.)
        parking_duration_h=max(0.,deadline-arrival_time_h)
    charging_cfg = scenario_config["charging_parameters"]
    # an immobile car (SoC at or below the stranded floor) in chronological physical-access Berlin runs cannot
    # leave its stop, so the plan's remaining stay must not bound its charge (it was deferred as missed_parking_window and
    # then retried through chains of short tows); it stays until charged (the session still ends at its target).
    _immobile = bool(causal and not _free_access  # every physical-access run (was Berlin only)
                     and float(agent.current_soc_percent) <= float(charging_cfg.get('stranded_soc_floor_percent', 5.0)) + 1e-9
                     and bool((charging_cfg.get('exact_road_access') or charging_cfg).get('depleted_tow_to_nearest_charger', True)))
    if _immobile:
        parking_duration_h = max(float(parking_duration_h), float(charging_cfg.get('immobile_min_stay_h', 12.0)))
    charge_efficiency = float(charging_cfg["charge_efficiency"])
    effective_alpha = float(decision.get("alpha", 1.0))
    if outage_active and decision.get("layer") in {"L0_safety", "L3_public"}:
        effective_alpha = min(effective_alpha, partial_charge_alpha)

    outage_set = set(outage_districts or set())

    # block L1_home / L2_work whenever the agent's home/work district is
    # blacked out. Without this, an agent with home_district in outage_districts
    # silently charges at home on a dead feeder.
    if outage_active and outage_set and decision.get("layer") == "L1_home":
        if int(agent.home_district) in outage_set:
            return {  # failed private attempt, recorded as deferred (strandings are battery-only)
                "stranded": False,
                "deferred": True,
                "deferred_event": {
                    "agent_id": int(agent.agent_id),
                    "day": int(scenario_config["_current_day"]),
                    "time_h": float(arrival_time_h),
                    "district_id": int(agent.home_district),
                    "node_id": int(agent.home_node),
                    "location_label": str(destination_label),
                    "reason": "home_power_outage",
                    "soc_percent": float(agent.current_soc_percent),
                    "private_outage_public_fallback": False,
                },
            }
    if outage_active and outage_set and decision.get("layer") == "L2_work":
        if agent.work_district is not None and int(agent.work_district) in outage_set:
            return {  # failed private attempt, recorded as deferred (strandings are battery-only)
                "stranded": False,
                "deferred": True,
                "deferred_event": {
                    "agent_id": int(agent.agent_id),
                    "day": int(scenario_config["_current_day"]),
                    "time_h": float(arrival_time_h),
                    "district_id": int(agent.work_district),
                    "node_id": -1 if agent.work_node is None else int(agent.work_node),
                    "location_label": str(destination_label),
                    "reason": "work_power_outage",
                    "soc_percent": float(agent.current_soc_percent),
                    "private_outage_public_fallback": False,
                },
            }

    location_kind = "public"
    power_kw = None
    station_id = decision.get("station_id")
    district_id = None
    node_id = None
    soc_before_charge_percent = float(agent.current_soc_percent)
    active_sessions_at_arrival = 0
    occupied_ports_at_arrival = 0
    queue_length_at_arrival = 0
    num_chargers_at_station = None
    queue_wait_max_h = None
    original_public_station: dict | None = None
    station_arrival_time_h = float(arrival_time_h)
    reroute_fields = _empty_reroute_fields(None, None)
    if decision["layer"] == "L1_home":
        location_kind = "home"
        power_kw = float(decision["charge_power_kw"])
        district_id = int(agent.home_district)
        station_id = None
        node_id = int(agent.home_node)
    elif decision["layer"] == "L2_work":
        location_kind = "work"
        power_kw = float(decision["charge_power_kw"])
        district_id = int(agent.work_district) if agent.work_district is not None else None
        station_id = None
        node_id = None if agent.work_node is None else int(agent.work_node)
    else:
        if selected_station is None or station_id is None:
            return {
                "stranded": True,
                "stranded_event": {
                    "agent_id": int(agent.agent_id),
                    "day": int(scenario_config["_current_day"]),
                    "time_h": float(arrival_time_h),
                    "district_id": int(agent.district_for_label(destination_label)),
                    "node_id": int(agent.node_for_label(destination_label)),
                    "location_label": str(destination_label),
                    "reason": "no_station_available",
                    "soc_percent": float(agent.current_soc_percent),
                },
            }
        location_kind = "public"
        power_kw = _public_power_kw(agent, selected_station, charging_cfg)
        district_id = int(selected_station["district_id"])
        node_id = int(selected_station["node"])
        original_public_station = dict(selected_station)
        reroute_fields = _empty_reroute_fields(original_public_station, original_public_station)

    def _target_and_energy_from_soc(base_soc_percent: float) -> tuple[float, float]:
        base_soc = float(base_soc_percent)
        target_soc = base_soc + effective_alpha * (
            100.0 - base_soc
        )
        # fast-charger SOC cap. At public DC chargers (50 kW and above), L3 sessions stop
        # at fast_charger_target_soc_percent (default 80%) — modelling that real users do
        # not wait for the slow 80->100% CV tail on a 150 kW charger. Config-overridable.
        # per-session Bernoulli — a `fast_charge_above_80_probability`
        # fraction of agents (default 0.0) ignores the cap and goes to 100 % even on
        # fast chargers. Combined with `realistic_cv_tail: true`, those sessions
        # are CV-tail-derated for accuracy.
        if decision.get("layer") == "L3_public" and location_kind == "public" and power_kw is not None and float(power_kw) >= 50.0:
            # panic_charge_to_full lifts the 80 % cap to 100 %
            # inside the elevated outage window. Realistic CV-tail derating below
            # already handles the longer charge time at high SOC.
            _in_window_now = is_in_elevated_window(
                scenario_config, int(scenario_config.get("_current_day", 1)),
                float(arrival_time_h)
            )
            _gate = scenario_config.get("_outage_response")  
            _panic_full = (bool(charging_cfg.get("panic_charge_to_full", False)) and _in_window_now
                           and _outage_behaviour_applies(scenario_config)) or (
                _gate is not None and bool(_gate["charge_to_full"]) and _in_window_now)  # competitive drivers charge to full
            if _panic_full:
                fast_cap_pct = 100.0
            else:
                _above_80_p = float(charging_cfg.get("fast_charge_above_80_probability", 0.0))
                if _above_80_p > 0.0 and float(scenario_config.get("_session_random_draw", 1.0)) < _above_80_p:
                    fast_cap_pct = 100.0
                else:
                    fast_cap_pct = float(charging_cfg.get("fast_charger_target_soc_percent", 80.0))
            target_soc = min(target_soc, fast_cap_pct)
        if decision.get("evcar_service_alpha") is not None:
            target_soc = apply_fractional_target_cap(
                float(target_soc),
                float(base_soc),
                float(decision["evcar_service_alpha"]),
            )
        # deliver only `cap_percent` of the requested top-up
        # during the partial-charging window (outage_start + awareness_lag onwards,
        # ending at outage end OR elevated window end depending on `active_window`).
        # No-op when `partial_charging.enabled` is false or window inactive.
        target_soc = apply_partial_charging_cap(
            float(target_soc),
            float(base_soc),
            scenario_config,
            int(scenario_config.get("_current_day", 1)),
            float(arrival_time_h),
        )
        energy_needed = max(
            0.0,
            (target_soc - float(base_soc)) * float(agent.battery_capacity_kwh) / 100.0,
        )
        return float(target_soc), float(energy_needed)

    charge_base_soc_percent = float(agent.current_soc_percent)
    target_soc_percent, energy_needed_kwh = _target_and_energy_from_soc(charge_base_soc_percent)
    min_charge_energy_kwh = float(
        charging_cfg.get(
            "public_min_charge_energy_kwh" if location_kind == "public" else "min_charge_energy_kwh",
            charging_cfg.get("min_charge_energy_kwh", 0.0),
        )
    )
    if energy_needed_kwh < min_charge_energy_kwh:
        return {
            "stranded": False,
            "skipped": True,
            "skip_reason": "below_min_charge_energy",
            "energy_needed_kwh": float(energy_needed_kwh),
            "min_charge_energy_kwh": float(min_charge_energy_kwh),
        }
    service_start_time_h = float(arrival_time_h)
    queue_wait_h = 0.0
    replace_reserved_slot = False
    if location_kind == "public" and selected_station is not None and station_id is not None:
        queue_wait_max_h = effective_queue_wait_max_h(
            scenario_config,
            int(scenario_config.get("_current_day", 1)),
            float(arrival_time_h),
            charging_cfg,
            soc_percent=float(agent.current_soc_percent),
            agent_id=int(agent.agent_id),
            master_seed=int(scenario_config.get("seed", 0)),
        )
        if _immobile and queue_wait_max_h is not None:  # record the limit actually applied to an immobile car (dev25-W3)
            queue_wait_max_h = max(float(queue_wait_max_h), float(parking_duration_h))
        blocked_districts = {int(d) for d in (unavailable_districts or set())}
        blocked_districts |= {int(d) for d in outage_set}
        origin_node = int(agent.node_for_label(destination_label))
        consumption_kwh_per_km = max(
            1e-9,
            float(agent.energy_consumption_kwh_100km) / 100.0,
        )
        full_range_km = (
            float(agent.current_soc_percent) / 100.0
            * float(agent.battery_capacity_kwh)
            / consumption_kwh_per_km
        )
        reach_fraction = float(charging_cfg.get("scheduler_relocation_range_fraction", 0.5))
        reachable_radius_km = max(0.0, full_range_km * reach_fraction)

        def _station_distance_km(station: dict) -> float:
            exact_access = get_access(charging_cfg)
            if exact_access is not None:
                origin = original_public_station.get("_access_origin")
                route = (exact_access.route_to_station(origin[0], origin[1], int(station["station_id"]))
                         if origin else exact_access.route_between_sites(int(original_public_station["station_id"]), int(station["station_id"])))
                return float(route.distance_km)
            if distance_lookup is None:
                return 0.0
            station_node = int(station.get("node", -1))
            distance = distance_lookup.get((origin_node, station_node))
            if distance is None:
                distance = distance_lookup.get((station_node, origin_node))
            return float("inf") if distance is None else float(distance)

        def _all_public_stations() -> list[dict]:
            stations: list[dict] = []
            for station_list in station_inventory_by_node.values():
                stations.extend(dict(station) for station in station_list)
            return stations

        parking_deadline_h = float(arrival_time_h) + float(parking_duration_h)

        def _evaluate_station(candidate_station: dict, request_time_h: float) -> dict:
            candidate_station_id = int(candidate_station["station_id"])
            reservations = _unexpired_station_reservations(
                station_end_times[int(candidate_station_id)],
                float(request_time_h),
            )
            active = _active_station_reservations(
                reservations,
                float(request_time_h),
            )
            active_end_times = sorted(float(end_time) for _start_time, end_time in active)
            cap = max(1, int(candidate_station["num_chargers"]))
            service_start = (
                float(request_time_h)
                if len(active) < cap
                else float(min(active_end_times))
            )
            if causal:
                # include the requests already waiting at this site (causal FIFO estimate)
                _off=(int(scenario_config['_current_day'])-1)*24.
                service_start=scenario_config['_causal_runtime'].predict_service_start(candidate_station_id,_off+float(request_time_h))-_off
            wait_h = max(0.0, service_start - float(request_time_h))
            available_h = max(
                0.0,
                float(parking_deadline_h) - service_start,
            )
            return {
                "station": candidate_station,
                "station_id": candidate_station_id,
                "active": active,
                "reservations": reservations,
                "cap": cap,
                "service_start_time_h": service_start,
                "queue_wait_h": wait_h,
                "available_charge_window_h": available_h,
                "active_sessions_at_arrival": int(len(active)),
                "distance_km": _station_distance_km(candidate_station),
                "feasible": bool(wait_h <= queue_wait_max_h + 1e-9 and available_h > 1e-9),
            }

        chosen_eval = _evaluate_station(selected_station, float(arrival_time_h))
        original_eval = dict(chosen_eval)
        balance_threshold_h = float(charging_cfg.get("scheduler_load_balance_threshold_h", 0.0))
        needs_load_balance = (
            not bool(chosen_eval["feasible"])
            or float(chosen_eval["queue_wait_h"]) > balance_threshold_h + 1e-9
        )
        # with physical exact road access (Berlin) the car drives to the charger, so the
        # scheduler's load balancing (any predicted wait > scheduler_load_balance_threshold_h, default 0) must not send it up
        # to half its range away or score all 4,452 sites with exact routing on every busy arrival. It now relocates only
        # when the chosen charger cannot serve it in time (infeasible), searches the road-nearest chargers from the car's
        # position within min(battery range, physical_access_max_km = 20 km), evaluates each at its own arrival time and
        # takes the least travel time + predicted wait. Free access (RBTS, Papers 1/2 scheduler) keeps the original rule.
        _phys_exact_reloc = bool(causal and not _free_access and get_access(charging_cfg) is not None
                                 and bool((charging_cfg.get("exact_road_access") or {}).get("physical_relocation_bounded", True)))
        if _phys_exact_reloc:
            needs_load_balance = not bool(chosen_eval["feasible"])
            # an immobile car may wait its whole stay, so a predicted wait
            # of ~10 h at a single-port charger still counted as feasible and the car was towed there, queued behind long
            # sessions and got nothing (agent 9029: 13.5 h at station 2084 while a 2-port charger 0.3 km away was free). An
            # immobile car is now also relocated when its predicted wait exceeds immobile_relocate_wait_h (default 0.25 h),
            # and only to a charger with a strictly shorter travel time + predicted wait (within the same 20 km cap).
            if (not needs_load_balance and _immobile
                    and float(chosen_eval["queue_wait_h"]) > float((charging_cfg.get("exact_road_access") or {}).get("immobile_relocate_wait_h", 0.25)) + 1e-9):
                needs_load_balance = True
            if needs_load_balance:
                _alts = []
                _pos = scenario_config.get("_causal_position") or {}
                _px, _py = _pos.get("x"), _pos.get("y")
                if (_px is None or _py is None) and original_public_station.get("_access_origin"):
                    _px, _py = original_public_station["_access_origin"][0], original_public_station["_access_origin"][1]
                if _px is not None and _py is not None:
                    _era = (charging_cfg.get("exact_road_access") or {})
                    _cap_km = float(_era.get("physical_access_max_km", 20.0))
                    _batt_km = max(0.0, (float(agent.current_soc_percent) / 100.0 - 0.05) * float(agent.battery_capacity_kwh)) / consumption_kwh_per_km
                    if _immobile:  # an immobile car is towed, so its (zero) battery range must not bound the search (dev36-H1 found no candidates)
                        _batt_km = _cap_km
                    _by_id = {int(s["station_id"]): s for rows in station_inventory_by_node.values() for s in rows}
                    for _r in get_access(charging_cfg).candidates(float(_px), float(_py), blocked_districts=blocked_districts,
                            maximum_distance_km=min(_batt_km, _cap_km), excluded_station_ids={int(station_id)},
                            limit=int(_era.get("physical_relocation_candidates", 12)), fallback_if_empty=False):
                        _cand = _by_id.get(int(_r.station_id))
                        if _cand is None:
                            continue
                        _ev = _evaluate_station(dict(_cand), float(arrival_time_h) + float(_r.travel_time_h))
                        if not bool(_ev["feasible"]):
                            continue
                        _alts.append((float(_r.travel_time_h) + float(_ev["queue_wait_h"]), float(_r.distance_km), int(_r.station_id), _ev))
                _best = min(_alts, key=lambda item: item[:3]) if _alts else None  # move only if strictly better
                if _best is not None and (not bool(chosen_eval["feasible"]) or _best[0] < float(chosen_eval["queue_wait_h"]) - 1e-9):
                    best_eval = _best[3]
                    selected_station = dict(best_eval["station"])
                    station_id = int(best_eval["station_id"])
                    power_kw = _public_power_kw(agent, selected_station, charging_cfg)
                    district_id = int(selected_station["district_id"])
                    node_id = int(selected_station["node"])
                    decision = dict(decision)
                    decision["station_id"] = int(station_id)
                    chosen_eval = best_eval
        if needs_load_balance and not _phys_exact_reloc:
            alternatives = []
            for candidate_station in _all_public_stations():
                candidate_station_id = int(candidate_station["station_id"])
                if candidate_station_id == int(station_id):
                    continue
                candidate_district = int(candidate_station.get("district_id", -1))
                if candidate_district in blocked_districts:
                    continue
                distance_km = _station_distance_km(candidate_station)
                if distance_lookup is not None and distance_km > reachable_radius_km + 1e-9:
                    continue
                candidate_eval = _evaluate_station(candidate_station, float(arrival_time_h))
                if not bool(candidate_eval["feasible"]):
                    continue
                locality_rank = 0 if candidate_district == int(district_id) else 1
                alternatives.append(
                    (
                        locality_rank,
                        float(candidate_eval["queue_wait_h"]),
                        float(candidate_eval["active_sessions_at_arrival"])
                        / max(1.0, float(candidate_eval["cap"])),
                        float(candidate_eval["distance_km"]),
                        candidate_station_id,
                        candidate_eval,
                    )
                )
            best_eval = min(alternatives, key=lambda item: item[:5])[5] if alternatives else None
            if best_eval is not None and (
                not bool(chosen_eval["feasible"])
                or float(best_eval["queue_wait_h"]) < float(chosen_eval["queue_wait_h"]) - 1e-9
            ):
                selected_station = dict(best_eval["station"])
                station_id = int(best_eval["station_id"])
                power_kw = _public_power_kw(agent, selected_station, charging_cfg)
                district_id = int(selected_station["district_id"])
                node_id = int(selected_station["node"])
                decision = dict(decision)
                decision["station_id"] = int(station_id)
                chosen_eval = best_eval

        reroute_fields, reroute_error = _physical_reroute_fields(
            agent_id=int(agent.agent_id),
            day=int(scenario_config["_current_day"]),
            original_station=original_public_station,
            final_station=selected_station,
            charging_cfg=charging_cfg,
            distance_lookup=distance_lookup,
            travel_time_lookup=travel_time_lookup,
            current_soc_percent=float(agent.current_soc_percent),
            battery_capacity_kwh=float(agent.battery_capacity_kwh),
            consumption_kwh_per_km=consumption_kwh_per_km,
            depleted_tow_available=bool(causal and not _free_access  # every physical-access run
                and bool((charging_cfg.get("exact_road_access") or charging_cfg).get("depleted_tow_to_nearest_charger", True))),
        )
        if reroute_error is not None:
            if bool(original_eval.get("feasible", False)):
                selected_station = dict(original_public_station)
                station_id = int(selected_station["station_id"])
                power_kw = _public_power_kw(agent, selected_station, charging_cfg)
                district_id = int(selected_station["district_id"])
                node_id = int(selected_station["node"])
                decision = dict(decision)
                decision["station_id"] = int(station_id)
                chosen_eval = original_eval
                reroute_fields = _empty_reroute_fields(original_public_station, original_public_station)
            else:
                failed_fields = dict(reroute_fields)
                failed_fields["station_arrival_time_h"] = float(arrival_time_h)
                return {
                    "stranded": False,
                    "deferred": True,
                    "deferred_event": {
                        "agent_id": int(agent.agent_id),
                        "day": int(scenario_config["_current_day"]),
                        "time_h": float(arrival_time_h),
                        "requested_start_time_h": float(arrival_time_h),
                        "service_start_time_h": float(arrival_time_h),
                        "station_arrival_time_h": float(arrival_time_h),
                        "district_id": int(district_id) if district_id is not None else -1,
                        "node_id": int(node_id) if node_id is not None else -1,
                        "station_id": int(station_id),
                        "location_label": str(destination_label),
                        "reason": str(reroute_error),
                        "failure_stage": "pre_submit",  
                        "soc_percent": float(agent.current_soc_percent),
                        "queue_wait_h": 0.0,
                        "queue_wait_max_h": float(queue_wait_max_h),
                        "active_sessions_at_arrival": int(chosen_eval.get("active_sessions_at_arrival", 0)),
                        "occupied_ports_at_arrival": int(min(int(chosen_eval.get("active_sessions_at_arrival", 0)), int(chosen_eval.get("cap", 1)))),
                        "queue_length_at_arrival": int(max(0, int(chosen_eval.get("active_sessions_at_arrival", 0)) - int(chosen_eval.get("cap", 1)))),
                        "num_chargers_at_station": int(chosen_eval.get("cap", 1)),
                        **failed_fields,
                    },
                }

        if causal and _free_access and float(reroute_fields.get("physical_reroute_h", 0.0)) > 0.0:
            # only the published engine's costed station-to-station reroute is driven
            _ro = reroute_fields.get("original_node")
            reroute_fields["access_route_id"] = scenario_config['_route_registry'].between(
                int(node_id if _ro is None else _ro), int(node_id))[0]
        elif causal and not _free_access:
            position = scenario_config['_causal_position']
            destination_xy = None
            if get_access(charging_cfg) is not None:
                site=get_access(charging_cfg).sites[int(station_id)]
                destination_xy=(float(site['x_25832']),float(site['y_25832']))
            access_route_id, access_route = scenario_config['_route_registry'].between(
                position['node'],int(node_id),
                None if position.get('x') is None else (position['x'],position['y']), destination_xy)
            if (get_access(charging_cfg) is None and int(position['node']) == int(node_id)
                    and float(charging_cfg.get("same_node_access_km", 2.0)) > 0.0):
                # on a node network (RBTS) a charger on the car's own node is still somewhere in that
                # neighbourhood. The access costs a marginal drive: the engine's same-node time range (8-12 min, as for
                # same-node station transfers) and `same_node_access_km` (default 2 km) with its energy. Berlin uses real
                # road routes, so this applies only without exact road access.
                _sn_h = _stable_uniform_h((int(agent.agent_id), int(scenario_config.get("_current_day", 1)), int(station_id), 'access'),
                    float(charging_cfg.get("same_node_station_transfer_min_h", 8.0 / 60.0)),
                    float(charging_cfg.get("same_node_station_transfer_max_h", 12.0 / 60.0)))
                access_route = dict(access_route); access_route['distance_km'] = float(charging_cfg.get("same_node_access_km", 2.0))
                access_route['travel_time_h'] = float(_sn_h)
            access_energy=float(access_route['distance_km'])*consumption_kwh_per_km
            # no 'reroute_drained_unreachable' dead end for the physical access leg; a vehicle
            # that cannot power it drives until empty and is towed the rest of the way (below).
            reroute_fields.update(reroute_distance_km=float(access_route['distance_km']),
                reroute_travel_time_h=float(access_route['travel_time_h']),physical_reroute_h=float(access_route['travel_time_h']),
                reroute_energy_kwh=access_energy,reroute_soc_drain_percent=100.*access_energy/agent.battery_capacity_kwh,
                access_route_id=access_route_id)
        if float(reroute_fields.get("reroute_soc_drain_percent", 0.0)) > 0.0:
            charge_base_soc_percent = max(
                0.0,
                float(agent.current_soc_percent) - float(reroute_fields["reroute_soc_drain_percent"]),
            )
            soc_before_charge_percent = float(charge_base_soc_percent)
            target_soc_percent, energy_needed_kwh = _target_and_energy_from_soc(charge_base_soc_percent)
            queue_wait_max_h = effective_queue_wait_max_h(
                scenario_config,
                int(scenario_config.get("_current_day", 1)),
                float(arrival_time_h),
                charging_cfg,
                soc_percent=float(charge_base_soc_percent),
                agent_id=int(agent.agent_id),
                master_seed=int(scenario_config.get("seed", 0)),
            )
            if _immobile and queue_wait_max_h is not None:  # record the limit actually applied to an immobile car (dev25-W3)
                queue_wait_max_h = max(float(queue_wait_max_h), float(parking_duration_h))

        station_arrival_time_h = float(arrival_time_h) + float(reroute_fields.get("physical_reroute_h", 0.0))
        if (causal and _free_access and get_access(charging_cfg) is None
                and float(charging_cfg.get("free_access_time_max_h", 0.0)) > 0.0):
            # dev34-F4 (replaces dev30-F1 and dev32-F3). RBTS free access (Papers 1/2) keeps the charger at the activity;
            # reaching and plugging in takes 5-10 min (free_access_time_min_h/max_h), drawn stably per
            # agent, day and station. dev30/dev32 delayed the charge request by that time; at 35,000 EVs this let other cars
            # take the charger chosen by the free-access ranking during the walk (herding: dev32 load test 29,048 queue
            # timeouts in 3 days, success 55%). The charger is now claimed on arrival (the driver is heading to it) and the
            # access time is taken off the charging window instead: the car loses 5-10 min of charging time, it never counts
            # as queue waiting, and no movement, position change or energy is involved. Recorded as access_time_h.
            _fa_h = _stable_uniform_h((int(agent.agent_id), int(scenario_config.get("_current_day", 1)), int(station_id), 'free_access'),
                float(charging_cfg.get("free_access_time_min_h", 5.0 / 60.0)),
                float(charging_cfg.get("free_access_time_max_h", 10.0 / 60.0)))
            _fa_h = min(float(_fa_h), max(0.0, float(parking_duration_h)))
            parking_duration_h = max(0.0, float(parking_duration_h) - float(_fa_h))
            parking_deadline_h = float(arrival_time_h) + float(parking_duration_h)
            reroute_fields["access_time_h"] = float(_fa_h)
        if causal and (not _free_access or float(reroute_fields.get("physical_reroute_h", 0.0)) > 0.0):
            origin_position=scenario_config['_causal_position']
            offset=(int(scenario_config['_current_day'])-1)*24.
            access_event={'agent_id':int(agent.agent_id),'day':int(scenario_config['_current_day']),
                'origin_node':int(origin_position['node']),'origin_district':int(origin_position['district']),
                'destination_node':int(node_id),'destination_district':int(district_id),
                'distance_km':float(reroute_fields['reroute_distance_km']),
                'soc_start_percent':float(agent.current_soc_percent),
                'route_id':reroute_fields['access_route_id'],'reason':'public_station_access'}
            drive_result=yield DriveRequest(agent,int(scenario_config['_current_day']),offset+float(arrival_time_h),
                offset+float(station_arrival_time_h),float(reroute_fields['reroute_energy_kwh']),access_event)
            station_arrival_time_h=float(drive_result['end_h'])-offset
            charge_base_soc_percent=float(agent.current_soc_percent)
            soc_before_charge_percent=float(charge_base_soc_percent)
            _access_towed=False
            if (drive_result['fraction']<1.-1e-9 and drive_result.get('outcome')!='simulation_horizon'
                    and scenario_config['_causal_runtime'].now<float(scenario_config['_causal_horizon_h'])-1e-9):
                _rest=1.-float(drive_result['fraction'])
                _tow_end=yield from _causal_tow(scenario_config,agent,int(scenario_config['_current_day']),
                    float(reroute_fields['reroute_distance_km'])*_rest,float(reroute_fields['physical_reroute_h'])*_rest,
                    origin_position,int(node_id),int(district_id),'public_station',reroute_fields['access_route_id'],
                    'battery_depleted_towed_to_charger',route_fraction_start=float(drive_result['fraction']))
                station_arrival_time_h=_tow_end-offset;_access_towed=True
                charge_base_soc_percent=float(agent.current_soc_percent);soc_before_charge_percent=float(charge_base_soc_percent)
            if (drive_result['fraction']<1.-1e-9 and not _access_towed) or scenario_config['_causal_runtime'].now>=float(scenario_config['_causal_horizon_h'])-1e-9:
                return {'stranded':False,'deferred':True,'halt':True,'deferred_event':{
                    'agent_id':int(agent.agent_id),'day':int(scenario_config['_current_day']),
                    'time_h':station_arrival_time_h,'district_id':int(district_id),'station_id':int(station_id),
                    'reason':drive_result['outcome'],'queue_wait_h':0.,'soc_percent':float(agent.current_soc_percent)}}
            if (not _immobile and not _free_access
                    and float(agent.current_soc_percent) <= float(charging_cfg.get('stranded_soc_floor_percent', 5.0)) + 1e-9
                    and bool((charging_cfg.get('exact_road_access') or charging_cfg).get('depleted_tow_to_nearest_charger', True))):
                # immobility was decided before the access drive. A car that ran empty on the way
                # (and was towed) reached the charger after its stay and was deferred, then left at 0%. It is now treated as
                # immobile on arrival: it stays until charged (at least immobile_min_stay_h) and does not abandon the queue.
                _immobile = True
                parking_duration_h = max(float(parking_duration_h),
                                         float(station_arrival_time_h) - float(arrival_time_h) + float(charging_cfg.get('immobile_min_stay_h', 12.0)))
                parking_deadline_h = float(arrival_time_h) + float(parking_duration_h)
                if queue_wait_max_h is not None:
                    queue_wait_max_h = max(float(queue_wait_max_h), float(parking_duration_h))
            if not _free_access:  # in free mode the car stays at its activity
                scenario_config['_causal_position']={'node':int(node_id),'district':int(district_id),'label':'public_station'}
                if destination_xy is not None:scenario_config['_causal_position'].update(x=destination_xy[0],y=destination_xy[1])
        if float(reroute_fields.get("physical_reroute_h", 0.0)) > 0.0 or causal:
            chosen_eval = _evaluate_station(selected_station, float(station_arrival_time_h))

        active_sessions = list(chosen_eval["active"])
        reservations_at_arrival = list(chosen_eval["reservations"])
        if not causal:
            station_end_times[int(station_id)] = reservations_at_arrival
        num_chargers_at_station = int(chosen_eval["cap"])
        active_sessions_at_arrival = int(chosen_eval["active_sessions_at_arrival"])
        occupied_ports_at_arrival = int(min(active_sessions_at_arrival, num_chargers_at_station))
        queue_length_at_arrival = int(max(0, active_sessions_at_arrival - num_chargers_at_station))
        service_start_time_h = float(chosen_eval["service_start_time_h"])
        queue_wait_h = float(chosen_eval["queue_wait_h"])
        if active_sessions_at_arrival >= num_chargers_at_station:
            replace_reserved_slot = True
            # queue timeout. If the projected wait exceeds queue_wait_max_h
            # (default 0.25 = 15 min), the agent abandons. We log this as a deferred
            # event with reason="queue_timeout" instead of letting them sit idle.
            # Simpler than full retry loop; retries deferred to a future iteration
            # because true retry needs re-running station selection.
            # when the agent's home/work/destination district is in
            # outage_set, allow a longer wait. Real users accept longer queues
            # when they know alternatives are scarce.
            # phase-conditional queue-wait limit. Inside the
            # elevated outage window, every agent (regardless of which district)
            # accepts the longer wait because the system-wide expectation is
            # scarcity. Outside, use the normal 0.25 h limit.
            if queue_wait_h > queue_wait_max_h and not _immobile:  # dev9-G4b; dev23-W2: an immobile car cannot abandon the queue
                return {
                    "stranded": False,
                    "deferred": True,
                    "deferred_event": {
                        "agent_id": int(agent.agent_id),
                        "day": int(scenario_config["_current_day"]),
                        "time_h": float(arrival_time_h),
                        "requested_start_time_h": float(arrival_time_h),
                        "service_start_time_h": float(service_start_time_h),
                        "station_arrival_time_h": float(station_arrival_time_h),
                        "district_id": int(district_id) if district_id is not None else -1,
                        "node_id": int(node_id) if node_id is not None else -1,
                        "station_id": int(station_id),
                        "location_label": str(destination_label),
                        "reason": "queue_timeout",
                        "failure_stage": "pre_submit",  
                        "soc_percent": float(agent.current_soc_percent),
                        "queue_wait_h": float(queue_wait_h),
                        "queue_wait_max_h": float(queue_wait_max_h),
                        "active_sessions_at_arrival": int(active_sessions_at_arrival),
                        "occupied_ports_at_arrival": int(occupied_ports_at_arrival),
                        "queue_length_at_arrival": int(queue_length_at_arrival),
                        "num_chargers_at_station": int(num_chargers_at_station),
                        **reroute_fields,
                    },
                }
    # bound the charge window by the agent's TRUE
    # parking duration, not the simulation-day boundary. The EV is physically
    # plugged in and charging continues across midnight; truncating at 24.0h
    # under-credited energy/SoC and produced ~1.69M spurious
    # `no_time_after_queue` connection failures (see OPTION1_DESIGN.md). For
    # sessions that already fit before 24h this is a no-op (parking<=24-arrival)
    # so non-boundary behaviour is byte-identical.
    available_charge_window_h = max(0.0, (float(arrival_time_h) + float(parking_duration_h)) - service_start_time_h)
    if not causal:
        available_charge_window_h = available_service_window(
            int(scenario_config.get("_current_day", 1)), service_start_time_h,
            available_charge_window_h, district_id, scenario_config.get("outage"))
    else:
        service_start_time_h = float(station_arrival_time_h)
        available_charge_window_h = max(0., float(arrival_time_h)+float(parking_duration_h)-service_start_time_h)
    if available_charge_window_h <= 1e-9:
        # "no_time_after_queue" — the agent's parking window
        # ended before the chosen station became free. In the original code this
        # was lumped into deferred_events.csv with reason="no_time_after_queue".
        # the project'schallenges that semantic: a parking-window miss
        # is closer to "did not attempt charging" than to "tried but queue
        # exceeded timeout" (which is the queue_timeout branch above).
        # Knob `deferral_strict_queue_timeout_only` (default False = back-compat):
        #   False → original behaviour, emit as deferred("no_time_after_queue")
        #   True  → emit a `missed_parking_window` event on the same channel
        #           so it can be filtered out in post-processing without
        #           changing the simulator's downstream control flow.
        # phase-conditional. Outside elevated window the
        # config knob's value applies as documented. Inside elevated window
        # the strict path is FORCED OFF so every queue failure (including
        # parking-window misses) is labelled `no_time_after_queue` and
        # contributes to the event-counted R_conn-evt drop. Result: R_conn-evt
        # shows the worst outage impact rather than masking parking-window
        # misses.
        _in_elev = is_in_elevated_window(
            scenario_config,
            int(scenario_config.get("_current_day", 1)),
            float(arrival_time_h),
        )
        _event_policy = str(charging_cfg.get("deferral_event_policy", "phase_current")).strip().lower()
        if _event_policy in {"strict_all_phases", "missed_parking_window_all_phases"}:
            _strict = True
        elif _event_policy in {"legacy_all_deferred", "no_time_after_queue_all_phases"}:
            _strict = False
        elif _in_elev:
            _strict = False
        else:
            _strict = bool(charging_cfg.get("deferral_strict_queue_timeout_only", False))
        _reason = "missed_parking_window" if _strict else "no_time_after_queue"
        return {
            "stranded": False,
            "deferred": True,
            "deferred_event": {
                "agent_id": int(agent.agent_id),
                "day": int(scenario_config["_current_day"]),
                "time_h": float(arrival_time_h),
                "district_id": int(district_id) if district_id is not None else int(agent.district_for_label(destination_label)),
                "node_id": int(node_id) if node_id is not None else int(agent.node_for_label(destination_label)),
                "location_label": str(destination_label),
                "reason": _reason,
                "failure_stage": "pre_submit",  
                "soc_percent": float(agent.current_soc_percent),
                "requested_start_time_h": float(arrival_time_h),
                "service_start_time_h": float(service_start_time_h),
                "station_arrival_time_h": float(station_arrival_time_h),
                "station_id": None if station_id is None else int(station_id),
                "queue_wait_h": float(queue_wait_h),
                "queue_wait_max_h": None if queue_wait_max_h is None else float(queue_wait_max_h),
                "active_sessions_at_arrival": int(active_sessions_at_arrival),
                "occupied_ports_at_arrival": int(occupied_ports_at_arrival),
                "queue_length_at_arrival": int(queue_length_at_arrival),
                "num_chargers_at_station": None if num_chargers_at_station is None else int(num_chargers_at_station),
                **reroute_fields,
            },
        }
    # realistic CV-tail derating for fast DC chargers. When the
    # session's *projected* end SOC is above 80 %, the charger tapers — real
    # 150-350 kW DC sessions slow to ~30-50 % of nameplate power as SOC > 80 %.
    # Knob `realistic_cv_tail`: when True (default False = back-compat), apply
    # an effective-power factor that integrates over the charging window:
    # below 80 % run at full nameplate, above 80 % run at `cv_tail_power_frac`
    # × nameplate (default 0.35 ≈ Tesla / Porsche tapering curves).
    # enforce CV-tail derating ALWAYS during the elevated
    # window (regardless of the config knob's value), because panic_charge_to_full
    # pushes target SOC to 100 % and the tail must be honoured for realistic
    # session-time + queue-impact accounting.
    _cv_tail_active = bool(charging_cfg.get("realistic_cv_tail", False)) or is_in_elevated_window(
        scenario_config,
        int(scenario_config.get("_current_day", 1)),
        float(arrival_time_h),
    )
    if (
        _cv_tail_active
        and location_kind == "public"
        and float(power_kw) >= 50.0
    ):
        _frac = float(charging_cfg.get("cv_tail_power_frac", 0.35))
        soc0 = float(charge_base_soc_percent)
        # Energy needed to climb from soc0 to 80 % at full power, then 80 → target at derated.
        if target_soc_percent <= 80.0 or soc0 >= 80.0:
            _eff_power_kw = float(power_kw) if soc0 < 80.0 else float(power_kw) * _frac
        else:
            kwh_to_80 = max(0.0, (80.0 - soc0) * float(agent.battery_capacity_kwh) / 100.0)
            kwh_after_80 = max(0.0, energy_needed_kwh - kwh_to_80)
            t_full = kwh_to_80 / max(1e-9, float(power_kw) * charge_efficiency)
            t_taper = kwh_after_80 / max(1e-9, float(power_kw) * _frac * charge_efficiency)
            t_total = max(1e-9, t_full + t_taper)
            _eff_power_kw = (kwh_to_80 + kwh_after_80) / (t_total * charge_efficiency)
        parking_limited_energy_kwh = float(available_charge_window_h) * _eff_power_kw * charge_efficiency
        energy_added_kwh = min(energy_needed_kwh, parking_limited_energy_kwh)
        charge_duration_h = 0.0 if _eff_power_kw <= 0.0 else energy_added_kwh / (_eff_power_kw * charge_efficiency)
        grid_power_kw = float(_eff_power_kw)
    else:
        parking_limited_energy_kwh = float(available_charge_window_h) * float(power_kw) * charge_efficiency
        energy_added_kwh = min(energy_needed_kwh, parking_limited_energy_kwh)
        charge_duration_h = 0.0 if power_kw <= 0.0 else energy_added_kwh / (float(power_kw) * charge_efficiency)
        grid_power_kw = float(power_kw)
    if energy_added_kwh < min_charge_energy_kwh:
        return {
            "stranded": False,
            "skipped": True,
            "skip_reason": "below_min_delivered_energy",
            "energy_needed_kwh": float(energy_needed_kwh),
            "energy_kwh": float(energy_added_kwh),
            "min_charge_energy_kwh": float(min_charge_energy_kwh),
        }
    # session may end after midnight; cap at the
    # agent's true parking end, not the 24.0h day boundary (events bin by
    # start time, so this registers correctly; SoC/energy already capped by
    # target SoC).
    end_time_h = min(float(arrival_time_h) + float(parking_duration_h),
                     float(service_start_time_h) + float(charge_duration_h))
    causal_result = None
    if causal:
        yield from pause_at(scenario_config, station_arrival_time_h)
        offset = (int(scenario_config['_current_day'])-1)*24.
        causal_result = yield ChargeRequest(agent, int(scenario_config['_current_day']),
            offset+float(station_arrival_time_h), offset+float(arrival_time_h)+float(parking_duration_h),
            int(district_id), None if station_id is None else int(station_id), int(node_id),
            float(grid_power_kw), charge_efficiency, float(energy_needed_kwh),
            # an immobile car also waits in the runtime queue until its stay ends (dev24 only relaxed the
            # predicted-wait check, so the runtime still timed it out after 15 min and it was towed on to another charger)
            (None if queue_wait_max_h is None else (max(float(queue_wait_max_h), float(parking_duration_h)) if _immobile else float(queue_wait_max_h))),
            str(location_kind), str(decision['layer']))
        energy_added_kwh = float(causal_result['energy_kwh'])
        service_start_time_h = float(causal_result['start_h'])-offset
        end_time_h = float(causal_result['end_h'])-offset
        queue_wait_h = float(causal_result['queue_wait_h'])
        charge_duration_h = max(0., end_time_h-service_start_time_h)
        if energy_added_kwh <= 1e-9:
            return {'stranded':False,'deferred':True,'deferred_event':{
                'agent_id':int(agent.agent_id),'day':int(scenario_config['_current_day']),
                'time_h':end_time_h,'arrival_time_h':end_time_h,
                'requested_start_time_h':float(arrival_time_h),'station_arrival_time_h':float(station_arrival_time_h),
                'service_start_time_h':service_start_time_h,'station_id':station_id,'district_id':district_id,
                'node_id':node_id,'reason':causal_result['interruption_reason'],'failure_stage':'runtime','queue_wait_h':queue_wait_h,
                'soc_percent':float(agent.current_soc_percent), 'energy_needed_kwh':float(energy_needed_kwh),
                **reroute_fields}}
    else:
        agent.current_soc_percent = min(
            100.0, float(charge_base_soc_percent) + 100.0 * energy_added_kwh / float(agent.battery_capacity_kwh))
    soc_after_charge_percent = float(agent.current_soc_percent)

    if location_kind == "public" and selected_station is not None and not causal:
        queue = station_queues[int(station_id)]
        queue.record_arrival(station_arrival_time_h, service_duration_h=max(charge_duration_h, 1e-6))
        elapsed_h = max(station_arrival_time_h, 0.5)
        queue.arrival_rate_per_h = len(queue.arrival_times_h) / elapsed_h
        if queue.service_durations_h:
            queue.service_rate_per_h = len(queue.service_durations_h) / sum(queue.service_durations_h)
        reservations = _unexpired_station_reservations(
            station_end_times[int(station_id)],
            float(station_arrival_time_h),
        )
        if replace_reserved_slot and reservations:
            # The queued EV consumes the charger slot that becomes available at
            # service_start_time_h. Remove exactly one such reservation before
            # adding the new end time; otherwise many queued EVs can all start
            # from the same earliest-free port.
            replace_idx = min(
                range(len(reservations)),
                key=lambda idx: abs(float(reservations[idx][1]) - float(service_start_time_h)),
            )
            reservations.pop(replace_idx)
        reservations.append((float(service_start_time_h), float(end_time_h)))
        station_end_times[int(station_id)] = sorted(reservations)
        active_now = _active_station_reservations(
            station_end_times[int(station_id)],
            float(station_arrival_time_h),
        )
        waiting_now = (
            1
            if float(service_start_time_h) > float(station_arrival_time_h)
            and float(end_time_h) > float(station_arrival_time_h)
            else 0
        )
        queue.current_queue_length = len(active_now) + waiting_now
        _refresh_node_queue_view(
            int(selected_station["node"]),
            node_queue_view,
            station_inventory_by_node,
            station_queues,
        )

    return {
        "stranded": False,
        "event": {
            "agent_id": int(agent.agent_id),
            "day": int(scenario_config["_current_day"]),
            "district_id": int(district_id) if district_id is not None else None,
            "station_id": None if station_id is None else int(station_id),
            "node": int(node_id) if node_id is not None else None,
            "location_kind": str(location_kind),
            "layer": str(decision["layer"]),
            "requested_start_time_h": float(arrival_time_h),
            "station_arrival_time_h": float(station_arrival_time_h),
            "service_start_time_h": float(service_start_time_h),
            "queue_wait_h": float(queue_wait_h),
            "queue_wait_max_h": None if queue_wait_max_h is None else float(queue_wait_max_h),
            "active_sessions_at_arrival": int(active_sessions_at_arrival),
            "occupied_ports_at_arrival": int(occupied_ports_at_arrival),
            "queue_length_at_arrival": int(queue_length_at_arrival),
            "num_chargers_at_station": None if num_chargers_at_station is None else int(num_chargers_at_station),
            "available_charge_window_h": float(available_charge_window_h),
            "start_time_h": float(service_start_time_h),
            "end_time_h": float(end_time_h),
            "power_kw": float(power_kw),
            "grid_power_kw": float(grid_power_kw),
            "energy_kwh": float(energy_added_kwh),
            "target_soc_percent": float(target_soc_percent),
            "energy_needed_kwh": float(energy_needed_kwh),
            "soc_before_charge_percent": float(soc_before_charge_percent),
            "soc_after_charge_percent": float(soc_after_charge_percent),
            **({"request_id":causal_result['request_id'],"planned_service_duration_h":causal_result['planned_service_duration_h'],"interruption_reason":causal_result['interruption_reason'],"unserved_energy_kwh":causal_result['unserved_energy_kwh']} if causal_result is not None else {}),
            **reroute_fields,
            # tariff per layer.
            # L1_home: household rate (selected_station may be irrelevant).
            # L2_work: workplace rate.
            # L3 / L0_safety on public chargers: station tariff.
            "tariff_eur_per_kwh": (
                float(charging_cfg.get("home_charge_tariff_eur_per_kwh", 0.0))
                if location_kind == "home"
                else float(charging_cfg.get("work_charge_tariff_eur_per_kwh", 0.0))
                if location_kind == "work"
                else (0.0 if selected_station is None else float(selected_station["tariff_eur_per_kwh"]))
            ),
        },
    }

def _refresh_node_queue_view(
    node_id: int,
    node_queue_view: dict[int, StationQueue],
    station_inventory_by_node: dict[int, list[dict]],
    station_queues: dict[int, StationQueue],
) -> StationQueue:
    stations = station_inventory_by_node.get(int(node_id), [])
    if not stations:
        raise KeyError(f"No station inventory exists for node {node_id}.")
    total_chargers = sum(int(station["num_chargers"]) for station in stations)
    arrival_rate_per_h = sum(float(station_queues[int(station["station_id"])].arrival_rate_per_h) for station in stations)
    service_rates = [
        (
            float(station_queues[int(station["station_id"])].service_rate_per_h),
            int(station["num_chargers"]),
        )
        for station in stations
    ]
    weighted_service_rate = sum(rate * weight for rate, weight in service_rates) / max(1, total_chargers)
    queue = node_queue_view.get(int(node_id))
    if queue is None:
        queue = StationQueue(
            station_id=int(node_id),
            node_id=int(node_id),
            num_chargers=int(total_chargers),
            arrival_rate_per_h=float(arrival_rate_per_h),
            service_rate_per_h=float(max(weighted_service_rate, 1e-6)),
        )
        node_queue_view[int(node_id)] = queue
    else:
        queue.num_chargers = int(total_chargers)
        queue.arrival_rate_per_h = float(arrival_rate_per_h)
        queue.service_rate_per_h = float(max(weighted_service_rate, 1e-6))
        queue.current_queue_length = sum(
            int(station_queues[int(station["station_id"])].current_queue_length) for station in stations
        )
    return queue


def _refresh_queue_state_for_time(
    station_queues: dict[int, StationQueue],
    station_end_times: dict[int, list],
    node_queue_view: dict[int, StationQueue],
    station_inventory_by_node: dict[int, list[dict]],
    current_time_h: float,
) -> None:
    # Hot path optimisation. Original implementation iterated every station
    # and every node unconditionally, paying:
    #   - _unexpired_station_reservations (full filter + normalise)
    #   - _active_station_reservations (RE-calls _unexpired_*, second pass)
    #   - a fresh list-comprehension over arrival_times_h with float() casts
    # On a 200-station sim with mostly-idle stations this was ~60s cumulative
    # per case at 1500 agents.
    #
    # Optimisations (semantics-preserving — outputs are bit-identical):
    #   1. Single pass over station_end_times[id]: detect any expired entries
    #      AND count active (start <= current < end) in one loop. The original
    #      did two passes (filter, then count). Result is mathematically
    #      identical because the same entries satisfy both checks.
    #   2. Skip the station_end_times[id] rewrite when nothing expired. The
    #      list is preserved sorted by writers, so leaving the old reference
    #      gives identical content. Saves the list-comp allocation.
    # Note: arrival_times_h is appended in agent-id order (NOT by arrival
    # time), so a sort-based fast path is INVALID. Iterate fully, but skip
    # the per-entry float() cast (record_arrival already stores floats).
    current = float(current_time_h)
    divisor = current if current > 0.5 else 0.5
    for station_id, queue in station_queues.items():
        sid_int = int(station_id)
        ends = station_end_times.get(sid_int, [])
        # --- station_end_times block ---
        if ends:
            need_filter = False
            n_active = 0
            for s_h, e_h in ends:
                if e_h <= current:
                    need_filter = True
                elif s_h <= current:
                    n_active += 1
            if need_filter:
                station_end_times[sid_int] = [r for r in ends if r[1] > current]
            queue.current_queue_length = n_active
        else:
            # Match original: when empty, queue length is 0 and the dict gets
            # an [] entry. Slightly cheaper to only write the missing slots.
            if sid_int not in station_end_times:
                station_end_times[sid_int] = []
            queue.current_queue_length = 0
        # --- arrival_rate_per_h block ---
        ats = queue.arrival_times_h
        past_count = 0
        for t in ats:
            if t <= current:
                past_count += 1
        queue.arrival_rate_per_h = past_count / divisor
    # v4 fused-loop refactor. Replaces ~200 _refresh_node_queue_view calls per
    # refresh with one inlined sweep. Iteration order over `stations` is
    # preserved, so float additions and weighted-service-rate division produce
    # bit-identical floats vs the original (CPython sum() is a left-fold,
    # equivalent to += accumulation in a for-loop). Saves ~5M Python frame
    # overheads per case at scale.
    for node_id, stations in station_inventory_by_node.items():
        if not stations:
            raise KeyError(f"No station inventory exists for node {node_id}.")
        nid_int = int(node_id)
        total_chargers = 0
        arrival_rate_per_h = 0.0
        weighted_numer = 0.0
        cur_len = 0
        for station in stations:
            s_int = int(station["station_id"])
            s_queue = station_queues[s_int]
            n_ch = int(station["num_chargers"])
            total_chargers += n_ch
            arrival_rate_per_h += float(s_queue.arrival_rate_per_h)
            weighted_numer += float(s_queue.service_rate_per_h) * n_ch
            cur_len += int(s_queue.current_queue_length)
        weighted_service_rate = weighted_numer / max(1, total_chargers)
        service_rate = float(max(weighted_service_rate, 1e-6))
        nv = node_queue_view.get(nid_int)
        if nv is None:
            nv = StationQueue(
                station_id=nid_int,
                node_id=nid_int,
                num_chargers=int(total_chargers),
                arrival_rate_per_h=float(arrival_rate_per_h),
                service_rate_per_h=service_rate,
            )
            node_queue_view[nid_int] = nv
        else:
            nv.num_chargers = int(total_chargers)
            nv.arrival_rate_per_h = float(arrival_rate_per_h)
            nv.service_rate_per_h = service_rate
            nv.current_queue_length = cur_len


def _append_state_segment(
    state_segments: list[dict],
    start_time_h: float,
    end_time_h: float,
    state: str,
    district_id: int,
    node_id: int | None,
    location_label: str,
    soc_start_percent: float,
    soc_end_percent: float,
    station_id: int | None = None,
    layer: str | None = None,
    location_kind: str | None = None,
    origin_label: str | None = None,
    destination_label: str | None = None,
) -> None:
    if float(end_time_h) <= float(start_time_h):
        return
    state_segments.append(
        {
            "start_time_h": float(start_time_h),
            "end_time_h": float(end_time_h),
            "state": str(state),
            "district_id": int(district_id),
            "node_id": None if node_id is None else int(node_id),
            "location_label": str(location_label),
            "soc_start_percent": float(soc_start_percent),
            "soc_end_percent": float(soc_end_percent),
            "station_id": None if station_id is None else int(station_id),
            "layer": None if layer is None else str(layer),
            "location_kind": None if location_kind is None else str(location_kind),
            "origin_label": None if origin_label is None else str(origin_label),
            "destination_label": None if destination_label is None else str(destination_label),
        }
    )


def _record_physical_reroute_trace(trace: dict, event: dict) -> None:
    distance_km = float(event.get("reroute_distance_km", 0.0) or 0.0)
    energy_kwh = float(event.get("reroute_energy_kwh", 0.0) or 0.0)
    physical_h = float(event.get("physical_reroute_h", 0.0) or 0.0)
    if distance_km <= 1e-9 and energy_kwh <= 1e-9 and physical_h <= 1e-9:
        return
    trace["distance_km"] = float(trace.get("distance_km", 0.0)) + max(0.0, distance_km)
    trace["driving_energy_kwh"] = float(trace.get("driving_energy_kwh", 0.0)) + max(0.0, energy_kwh)
    trace["physical_reroute_distance_km"] = (
        float(trace.get("physical_reroute_distance_km", 0.0)) + max(0.0, distance_km)
    )
    trace["physical_reroute_energy_kwh"] = (
        float(trace.get("physical_reroute_energy_kwh", 0.0)) + max(0.0, energy_kwh)
    )
    trace["physical_reroute_h"] = (
        float(trace.get("physical_reroute_h", 0.0)) + max(0.0, physical_h)
    )
    trace["physical_reroute_events"] = int(trace.get("physical_reroute_events", 0)) + 1
    soc_before = event.get("soc_before_charge_percent")
    try:
        soc_before_f = float(soc_before)
    except (TypeError, ValueError):
        return
    if np.isfinite(soc_before_f):
        trace["min_soc_percent_during_day"] = min(
            float(trace.get("min_soc_percent_during_day", soc_before_f)),
            soc_before_f,
        )

def _materialize_agent_timestep_states(
    agent_id: int,
    day: int,
    day_type: str,
    time_step_minutes: int,
    state_segments: list[dict],
    outage_config: dict,
    fallback_district: int,
    fallback_node: int,
    fallback_label: str,
    fallback_soc_percent: float,
) -> list[dict]:
    if not state_segments:
        state_segments = [
            {
                "start_time_h": 0.0,
                "end_time_h": 24.0,
                "state": "parking",
                "district_id": int(fallback_district),
                "node_id": int(fallback_node),
                "location_label": str(fallback_label),
                "soc_start_percent": float(fallback_soc_percent),
                "soc_end_percent": float(fallback_soc_percent),
                "station_id": None,
                "layer": None,
                "location_kind": None,
                "origin_label": None,
                "destination_label": None,
            }
        ]
    ordered_segments = sorted(state_segments, key=lambda segment: (segment["start_time_h"], segment["end_time_h"]))
    rows = []
    total_bins = int((24 * 60) / int(time_step_minutes))
    segment_index = 0
    for time_bin in range(total_bins):
        bin_start_h = float(time_bin * time_step_minutes / 60.0)
        hour_of_day = bin_start_h
        midpoint_h = bin_start_h + float(time_step_minutes) / 120.0
        while segment_index + 1 < len(ordered_segments) and midpoint_h >= ordered_segments[segment_index]["end_time_h"]:
            segment_index += 1
        segment = ordered_segments[segment_index]
        if not (float(segment["start_time_h"]) <= midpoint_h < float(segment["end_time_h"])):
            segment = _find_segment_for_time(ordered_segments, midpoint_h) or segment
        duration_h = max(1e-9, float(segment["end_time_h"]) - float(segment["start_time_h"]))
        progress = min(1.0, max(0.0, (midpoint_h - float(segment["start_time_h"])) / duration_h))
        soc_percent = float(segment["soc_start_percent"]) + progress * (
            float(segment["soc_end_percent"]) - float(segment["soc_start_percent"])
        )
        rows.append(
            {
                "agent_id": int(agent_id),
                "day": int(day),
                "day_type": str(day_type),
                "time_bin": int(time_bin),
                "hour_of_day": float(hour_of_day),
                "state": str(segment["state"]),
                "district_id": int(segment["district_id"]),
                "node_id": None if segment["node_id"] is None else int(segment["node_id"]),
                "location_label": str(segment["location_label"]),
                "station_id": None if segment["station_id"] is None else int(segment["station_id"]),
                "layer": "" if segment["layer"] is None else str(segment["layer"]),
                "location_kind": "" if segment["location_kind"] is None else str(segment["location_kind"]),
                "origin_label": "" if segment["origin_label"] is None else str(segment["origin_label"]),
                "destination_label": "" if segment["destination_label"] is None else str(segment["destination_label"]),
                "soc_percent": float(soc_percent),
                "outage_active": bool(
                    outage_districts_at(day=day, hour_in_day=midpoint_h, outage_config=outage_config)
                ),
            }
        )
    return rows

def _find_segment_for_time(state_segments: list[dict], hour_of_day: float) -> dict | None:
    for segment in state_segments:
        if float(segment["start_time_h"]) <= float(hour_of_day) < float(segment["end_time_h"]):
            return segment
    return None

def _labels_to_stop_dicts(labels: list[str], agent: EVAgentState) -> list[dict]:
    stops = []
    for label in labels:
        stops.append(
            {
                "label": str(label),
                "node": int(agent.node_for_label(str(label))),
                "district": int(agent.district_for_label(str(label))),
                "x": getattr(agent, f"{str(label).lower()}_x", None),
                "y": getattr(agent, f"{str(label).lower()}_y", None),
                "departure_time_h": None,
                "arrival_time_h": None,
                "source": "synthetic",
            }
        )
    return stops


def _population_daily_plan_stops(
    agent: EVAgentState,
    scenario_config: dict,
) -> list[dict] | None:
    trip_cfg = scenario_config.get("trip_chain", {}) or {}
    if str(trip_cfg.get("source", "")).lower() != "population_daily_plan":
        return None
    raw_plan = getattr(agent, "daily_plan", None)
    if not raw_plan:
        return None
    stops: list[dict] = []
    for raw in raw_plan:
        try:
            label = str(raw.get("label", "O"))
            node = int(raw["node"])
            district = int(raw["district"])
        except (KeyError, TypeError, ValueError):
            continue
        stops.append(
            {
                "label": label,
                "node": node,
                "district": district,
                "x": _optional_float(raw.get("x")),
                "y": _optional_float(raw.get("y")),
                "arrival_time_h": _optional_float(raw.get("arrival_time_h")),
                "departure_time_h": _optional_float(raw.get("departure_time_h")),
                "leg_dist_km_to_next": _optional_float(raw.get("leg_dist_km_to_next")),
                "leg_travel_time_h_to_next": _optional_float(raw.get("leg_travel_time_h_to_next")),
                "activity_type": str(raw.get("activity_type", "")),
                "facility_id": raw.get("facility_id"),
                "matsim_facility_id": raw.get("matsim_facility_id"),
                "facility_id_source": raw.get("facility_id_source"),
                "coordinate_source": raw.get("coordinate_source"),
                # keep the plan's outside-network flag; the dev16 depleted-car tow to a charger must skip stops
                # outside Berlin, where the network has no chargers (dev16 dropped the flag and towed such cars up to 90 km).
                "outside_berlin": bool(raw.get("outside_berlin", False)),
                "source": "population_daily_plan",
            }
        )
    if len(stops) < 2:
        return None
    if stops[0].get("departure_time_h") is None:
        stops[0]["departure_time_h"] = 0.0
    # Keep the 24 h simulator contract. Later/negative MATSim times are rare
    # but can appear through malformed source rows; clamp them here rather
    # than letting one bad plan poison the whole run.
    for stop in stops:
        for key in ("arrival_time_h", "departure_time_h"):
            if stop.get(key) is not None:
                stop[key] = min(24.0, max(0.0, float(stop[key])))
    return stops


def _optional_float(value) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(out):
        return None
    return out


def _stops_to_chain_type(stops: list[dict]) -> str:
    labels = [str(stop.get("label", "O"))[:1] for stop in stops]
    tokens = [a + b for a, b in zip(labels[:-1], labels[1:])]
    return "-".join(tokens) if tokens else labels[0]
