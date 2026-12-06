from __future__ import annotations
from evcn.simulation.outage import available_service_window
from evcn.case_studies.road_context import get_access

from collections import defaultdict
import heapq
import hashlib
import json
import logging
import math
import platform
import subprocess
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import os
import time

from evcn.agents.ev_agent import EVAgentState
from evcn.analysis.aggregator import aggregate_station_reports
from evcn.config import (
    load_config,
    load_config_like,
    merge_dicts,
    project_root,
    resolve_path,
    sha256_file,
)
from evcn.network.build_network import build_or_load_district_network
from evcn.network.operations import LoadSheddingState
from evcn.network.power_flow import (
    apply_bus_outage,
    create_rbts_power_network,
    set_proportional_dispatch,
)
from evcn.case_studies.power_case import PowerCase
from evcn.network.protection_aware import evaluate_relay_serviceability
from evcn.qos.basic_metrics import calculate_nvd_both
from evcn.qos.energy_balance import compute_energy_balance
from evcn.simulation.optional_control import validate_optional_control
from evcn.qos.enhanced_metrics import build_state_count_frame, calculate_station_waiting_metrics
from evcn.qos.tipping_point import compute_district_tipping_flags, extract_system_tipping_points
from evcn.queuing.station_queue import StationQueue
from evcn.simulation.agent_day import (
    _empty_reroute_fields,
    _physical_reroute_fields,
    process_agent_day,
)
from evcn.simulation.outage import build_day_type_calendar, hour_to_time_bin, outage_districts_at
from evcn.network.relay_state import RelayState
from evcn.observability import emit as _emit_event
from evcn.observability.schema import (
    build_run_end_event as _build_run_end_event,
    build_run_start_event as _build_run_start_event,
    build_tick_event as _build_tick_event,
)

LOGGER = logging.getLogger(__name__)
_MIN_RECOMMENDED_SAMPLE = 3500

# Layer-3 acceleration: optional numba JIT on the bin-overlap inner kernel.
# Falls back transparently if numba is unavailable.
try:
    from numba import njit as _njit
    _HAVE_NUMBA = True
except ImportError:
    _HAVE_NUMBA = False
    def _njit(*args, **kwargs):
        if len(args) == 1 and callable(args[0]):
            return args[0]
        def _wrap(fn):
            return fn
        return _wrap

@_njit(cache=True)
def _iter_bin_overlap_arrays(
    start_time_h: float,
    end_time_h: float,
    time_step_minutes: int,
):
    """Numba-friendly variant of `_iter_bin_overlap_fractions`.

    Returns (bins_array, fractions_array) instead of being a generator,
    so it can be JIT-compiled. The outer Python helper
    `_iter_bin_overlap_fractions` wraps this for backward compatibility.
    """
    bin_duration_h = float(time_step_minutes) / 60.0
    if end_time_h <= start_time_h or bin_duration_h <= 0.0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)
    start_bin = int(start_time_h / bin_duration_h)
    end_hour = end_time_h - 1e-9
    if end_hour < start_time_h:
        end_hour = start_time_h
    end_bin = int(end_hour / bin_duration_h)
    n = end_bin - start_bin + 1
    bins_out = np.empty(n, dtype=np.int64)
    fracs_out = np.empty(n, dtype=np.float64)
    j = 0
    for k in range(n):
        time_bin = start_bin + k
        bin_start_h = float(time_bin) * bin_duration_h
        bin_end_h = bin_start_h + bin_duration_h
        a = end_time_h if end_time_h < bin_end_h else bin_end_h
        b = start_time_h if start_time_h > bin_start_h else bin_start_h
        overlap_h = a - b
        if overlap_h > 0.0:
            bins_out[j] = time_bin
            fracs_out[j] = overlap_h / bin_duration_h
            j += 1
    return bins_out[:j], fracs_out[:j]

# Validation constants for population size and energy-balance checks.
PUBLICATION_SAMPLE_SIZE = 35000
SMOKE_FLOOR = 3500
BUS_TO_DISTRICT_25 = {
    1: 1, 2: 1, 3: 1,
    4: 2, 5: 2, 6: 2, 7: 2,
    8: 3, 9: 3, 10: 3, 11: 3, 12: 3,
    13: 4, 14: 4, 15: 4,
    16: 5, 17: 5, 18: 5, 19: 5,
    20: 6, 21: 6, 22: 6, 23: 6, 24: 6, 25: 6,
}

def _bus_to_district_map(n_buses: int) -> dict[int, int]:
    if int(n_buses) <= 6:
        return {bus_id: bus_id for bus_id in range(1, int(n_buses) + 1)}
    return BUS_TO_DISTRICT_25

def run_simulation(
    config: dict | str | Path,
    *,
    _checkpoint_dir: Path | None = None,
    _resume_from_checkpoint: bool = False,
    _hot_swap_config_path: Path | None = None,
    _workers_within: int = 1,
) -> dict[str, str]:
    """Run an EVCN simulation end-to-end.

    Optional checkpoint / resume / hot-swap kwargs (used by the resumable
    runner under ``scripts/run_resumable.py``):

    - ``_checkpoint_dir``: if set, the simulator writes ``day_NNN.pkl`` into
      this directory after every simulated day, and checks for the sentinel
      files ``PAUSE`` (graceful exit, partial CSVs) and ``STOP`` (abort).
    - ``_resume_from_checkpoint``: if true, the simulator looks for the
      latest ``day_NNN.pkl`` in ``_checkpoint_dir`` and resumes from day
      N+1. Otherwise it starts fresh.
    - ``_hot_swap_config_path``: if set, before each day starts the
      simulator reads the JSON file at this path (if present) and merges
      its contents into the runtime ``config_data`` for *hot-swappable*
      keys only. Hot-swappable keys are listed in ``HOT_SWAPPABLE_KEYS``
      below; structural keys (population, network, simulation horizon,
      seed) are rejected.
    - ``_workers_within``: Layer-2 parallelism. When > 1, the per-day agent
      loop is split into K=_workers_within chunks; each chunk runs in a
      child process against a deep-copy snapshot of station state. Carries
      a documented snapshot-semantics bias (~2-5 % deviation in station
      occupancy at K=4, growing with K) — bounded by chunk size, far
      smaller than seed variance. Default 1 = serial, byte-identical to
      historical behaviour.

    All four kwargs default to no-op, so existing call sites are unaffected.
    """
    return _run_simulation_impl(
        config,
        _checkpoint_dir=_checkpoint_dir,
        _resume_from_checkpoint=_resume_from_checkpoint,
        _hot_swap_config_path=_hot_swap_config_path,
        _workers_within=int(_workers_within),
    )

# Hot-swappable keys: keys in this list can be safely changed mid-simulation
# (between days). Any other key in the live JSON is rejected with a
# warning. Structural keys (population, network topology, fleet size,
# simulation horizon, seed) are NOT in this list.
HOT_SWAPPABLE_KEY_PREFIXES = (
    "charging_parameters_override",
    "charging_policy",
    "dynamic_pricing",
    "grid_reactive",
    "outage_behaviour",
    "station_selection",
    "night_activity",
    "trip_chain",
    # Outage timing knobs are hot-swappable too — the user might want to
    # extend the outage or trigger a second one mid-run.
    "outage",
)

def _checkpoint_state(
    *,
    day_completed: int,
    agents: list,
    station_queues: dict,
    station_end_times: dict,
    node_queue_view: dict,
    relay_state,
    shed_state,
    accumulated_frames: dict,
    config_data_excerpt: dict,
    checkpoint_dir: Path,
) -> Path:
    """Pickle the simulator state at end of `day_completed` and return path."""
    import pickle as _pickle
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "day_completed": int(day_completed),
        "agents": agents,
        "station_queues": station_queues,
        "station_end_times": station_end_times,
        "node_queue_view": node_queue_view,
        "relay_state": relay_state,
        "shed_state": shed_state,
        "accumulated_frames": accumulated_frames,
        "config_data_excerpt": config_data_excerpt,
        "checkpoint_format_version": 1,
    }
    out = checkpoint_dir / f"day_{int(day_completed):03d}.pkl"
    tmp = out.with_suffix(".pkl.tmp")
    with tmp.open("wb") as fh:
        _pickle.dump(payload, fh, protocol=_pickle.HIGHEST_PROTOCOL)
    tmp.replace(out)
    # Latest-pointer for convenience
    latest = checkpoint_dir / "latest.pkl"
    if latest.exists() or latest.is_symlink():
        try:
            latest.unlink()
        except OSError:
            pass
    try:
        latest.symlink_to(out.name)
    except OSError:
        # Symlinks may fail on some filesystems; fall back to a copy of the path
        latest.write_text(out.name)
    return out

def _load_latest_checkpoint(checkpoint_dir: Path) -> dict | None:
    import pickle as _pickle
    if not checkpoint_dir.exists():
        return None
    cands = sorted(checkpoint_dir.glob("day_*.pkl"))
    if not cands:
        return None
    latest = cands[-1]
    with latest.open("rb") as fh:
        return _pickle.load(fh)

def _apply_hot_swap(config_data: dict, hot_swap_path: Path) -> list[str]:
    """Read a JSON delta file and merge hot-swappable keys into ``config_data``.
    Returns a list of human-readable change descriptions."""
    if not hot_swap_path or not hot_swap_path.exists():
        return []
    try:
        delta = json.loads(hot_swap_path.read_text())
    except Exception as exc:
        LOGGER.warning("Hot-swap config %s could not be parsed: %s", hot_swap_path, exc)
        return []
    changes: list[str] = []
    for key, value in delta.items():
        if not any(key.startswith(p) for p in HOT_SWAPPABLE_KEY_PREFIXES) and key not in (
            list(HOT_SWAPPABLE_KEY_PREFIXES)
        ):
            LOGGER.warning("Hot-swap rejected key %r — not in HOT_SWAPPABLE_KEY_PREFIXES.", key)
            continue
        if isinstance(value, dict) and isinstance(config_data.get(key), dict):
            old = dict(config_data[key])
            config_data[key] = {**config_data[key], **value}
            changes.append(f"merged {key}: keys updated = {sorted(value.keys())}")
        else:
            old = config_data.get(key)
            config_data[key] = value
            changes.append(f"set {key}: {old!r} -> {value!r}")
    if changes:
        # Audit log
        audit = hot_swap_path.parent / "hotswap.audit.log"
        with audit.open("a") as fh:
            for line in changes:
                fh.write(f"{datetime.now().isoformat()} {line}\n")
    return changes

def _run_simulation_impl(
    config: dict | str | Path,
    *,
    _checkpoint_dir: Path | None = None,
    _resume_from_checkpoint: bool = False,
    _hot_swap_config_path: Path | None = None,
    _workers_within: int = 1,
) -> dict[str, str]:
    config_data = _materialize_runtime_config(config)
    engine_source_bytes = {
        str(p.relative_to(project_root())): p.read_bytes()
        for p in sorted((project_root()/"src"/"evcn").rglob("*.py"))
        if not p.name.startswith("._")
    }
    config_data["_engine_source_manifest"] = {name: hashlib.sha256(data).hexdigest() for name,data in engine_source_bytes.items()}
    _enforce_sample_size_guard(config_data)
    _validate_runtime_config(config_data)
    validate_optional_control(config_data)
    scenario_id = str(config_data["scenario_id"])
    seed = int(config_data["seed"])
    simulation_cfg = config_data["simulation"]
    num_days = int(simulation_cfg["num_days"])
    time_step_minutes = int(simulation_cfg.get("time_step_minutes", 30))
    time_bins_per_day = int((24 * 60) / time_step_minutes)
    _base_charging = load_config(resolve_path("config/charging.yaml", project_root()))["charging"]
    # Scenarios may provide a `charging_parameters_override` block; merge it on top of base.
    _override = config_data.get("charging_parameters_override", {})
    config_data["charging_parameters"] = {**_base_charging, **_override}
    # hierarchical._charging_config() reads charging.yaml directly via lru_cache, so scenario
    # overrides need env-var plumbing to reach the decision layer. Workers spawned below
    # inherit this env at spawn time on Windows.
    import os as _os
    if "safety_alpha" in _override:
        _os.environ["EVCN_SAFETY_ALPHA"] = str(float(_override["safety_alpha"]))
    else:
        _os.environ.pop("EVCN_SAFETY_ALPHA", None)
    observability_cfg = dict(config_data.get("observability", {}))

    # scenario YAML can override selected `network` keys (length_scale etc.)
    # via a `network_override` block. The override applies in-process only, and forces a
    # separate network cache directory keyed on `force_rebuild_cache_key` so the default
    # 2.5x cache is never contaminated. Safe to leave absent (backward-compat).
    _net_override = config_data.get("network_override", {})
    if _net_override:
        _cache_key = str(_net_override.get("force_rebuild_cache_key", "override"))
        # Mitigation M1/M3/M4: optional per-district charger count override. If present,
        # merge into network.fixed_chargers_by_district BEFORE building the network.
        _chg_override = _net_override.get("fixed_chargers_by_district_override") or {}
        _base_chargers = dict(config_data["network"].get("fixed_chargers_by_district", {}))
        if _chg_override:
            _base_chargers.update({str(k): int(v) for k, v in _chg_override.items()})
            LOGGER.info("Mitigation charger override: %s -> %s",
                        dict(config_data["network"].get("fixed_chargers_by_district", {})),
                        _base_chargers)
        config_data["network"] = {
            **config_data["network"],
            **{k: v for k, v in _net_override.items() if k not in ("force_rebuild_cache_key", "fixed_chargers_by_district_override")},
            "fixed_chargers_by_district": _base_chargers,
            "cache_dir": f"data/network_cache_{_cache_key}",
        }
        LOGGER.info(
            "plumbing: network_override applied keys=%s, cache_dir=%s",
            [k for k in _net_override if k not in ("force_rebuild_cache_key", "fixed_chargers_by_district_override")],
            config_data["network"]["cache_dir"],
        )

    # Mitigation M1/M2/M4: generator scale factor (raises 280 MW → 320 MW when factor ≈ 1.143).
    _pwr_override = config_data.get("power_override") or {}
    if _pwr_override.get("generator_scale_factor"):
        _sf = float(_pwr_override["generator_scale_factor"])
        _scaled = deepcopy(config_data["power"])
        for g in _scaled["generators"]:
            g["p_mw"] = float(g["p_mw"]) * _sf
        config_data["power"] = _scaled
        _new_total = sum(float(g["p_mw"]) for g in _scaled["generators"])
        LOGGER.info("Mitigation gen-scale: factor=%.4f  new_total=%.1f MW", _sf, _new_total)

    results_root = resolve_path(config_data["results_dir"], project_root()) / scenario_id
    results_root.mkdir(parents=True, exist_ok=True)
    if config_data.get("simulation", {}).get("execution_mode") == "chronological":
        import zipfile
        with zipfile.ZipFile(results_root / "engine_source_at_start.zip", "w", zipfile.ZIP_DEFLATED) as source_zip:
            for name,data in engine_source_bytes.items():source_zip.writestr(name,data)
            source_zip.writestr("SOURCE_MANIFEST.json", json.dumps(config_data["_engine_source_manifest"], indent=2))
        (results_root / "input_config_at_start.json").write_text(json.dumps(config_data, indent=2, default=str)+"\n", encoding="utf-8")

    # Observability run_start event. Default registry is empty, so this is a
    # no-op for runs with no subscribers; the dashboard subscribes when launched.
    _run_id = str(config_data.get("run_id") or scenario_id)
    try:
        _emit_event(_build_run_start_event(
            run_id=_run_id, scenario_id=scenario_id, config_data=config_data,
        ))
    except Exception as _exc:
        LOGGER.debug("observability run_start failed: %s", _exc)

    graph, distance_lookup, _nodes_df, _links_df, stations_df, summary = build_or_load_district_network(
        config=config_data,
        force_rebuild=False,
    )
    population_df, original_population_size = _load_population_frame(config_data, seed=seed)
    if config_data.get("run_mode") == "production" and len(population_df) != int(config_data["population_sample_size"]):
        raise ValueError("The production population file does not contain the declared full fleet; no sampled or short-file substitution is permitted.")
    agents = _build_agent_states(population_df, config_data)
    # When `scale_sample_to_population` is true the run uses a representative
    # subsample but reports metrics scaled back to the full configured fleet, so
    # large sweeps can keep wall-clock manageable without distorting headline numbers.
    population_weight = (
        float(original_population_size) / float(len(population_df))
        if bool(config_data.get("scale_sample_to_population", False)) and len(population_df) > 0
        else 1.0
    )
    if len(population_df) < _MIN_RECOMMENDED_SAMPLE:
        LOGGER.warning(
            "Population sample size %d is below the recommended minimum %d for stable queue metrics.",
            len(population_df),
            _MIN_RECOMMENDED_SAMPLE,
        )
    represented_population = float(len(population_df)) * float(population_weight)
    power_load_weight = population_weight if bool(config_data.get("scale_power_loads", False)) else 1.0
    station_inventory = _build_station_inventory(stations_df, config_data, seed=seed)
    station_inventory_by_node = _group_station_inventory_by_node(station_inventory)
    station_queues = {
        int(row["station_id"]): StationQueue(
            station_id=int(row["station_id"]),
            node_id=int(row["node"]),
            num_chargers=int(row["num_chargers"]),
            arrival_rate_per_h=0.0,
            service_rate_per_h=1.0,
        )
        for _, row in station_inventory.iterrows()
    }
    node_queue_view = _build_initial_node_queue_view(station_inventory_by_node)
    station_end_times = {int(station_id): [] for station_id in station_queues}
    base_load_profile_df = pd.read_csv(resolve_path(config_data["power"]["base_load_profile_source"], project_root()), comment="#")
    if _base_profile_time_bin_count(base_load_profile_df) != time_bins_per_day:
        raise ValueError(
            f"Base-load profile row count {len(base_load_profile_df)} does not match the configured {time_bins_per_day} time bins."
        )

    # scenarios may opt in to a 3-state {weekday, saturday, sunday}
    # calendar via `day_type_calendar.sunday_aware: true`. After warmup, the
    # production week restarts so day 3 can be Monday in final-run scenarios.
    _day_type_cfg = config_data.get("day_type_calendar", {}) or {}
    day_types = build_day_type_calendar(
        num_days,
        sunday_aware=bool(_day_type_cfg.get("sunday_aware", False)),
        warmup_days=int(simulation_cfg.get("warmup_days", 0)),
        production_start_weekday=int(_day_type_cfg.get("production_start_weekday", 0)),
    )
    trace_rows = []
    _trace_log = None  # LAB-D
    station_history_frames = []
    aggregated_frames = []
    bus_voltage_frames = []
    line_loading_frames = []
    system_summary_frames = []
    daily_metric_rows = []
    stranded_frames = []
    deferred_frames = []
    charging_event_frames = []
    recovery_action_frames = []
    agent_state_partition_rows = []

    # MCS semantics — reset SOC each day on baseline scenarios. Sequential
    # (outage) scenarios override reset_soc_each_day=false in their YAML.
    mcs_cfg = config_data.get("mcs", {})
    reset_soc_each_day = bool(mcs_cfg.get("reset_soc_each_day", False))
    soc_low = float(mcs_cfg.get("day_start_soc_distribution", {}).get("low_percent", 50.0))
    soc_high = float(mcs_cfg.get("day_start_soc_distribution", {}).get("high_percent", 80.0))

    # Progress reporting — emit a percentage-of-day line per agent batch so a
    # sidecar watcher (or tail -f) can render a bar. Controlled by env vars:
    #   EVCN_PROGRESS_STEPS (default 20)   -> number of updates per day
    #   EVCN_PROGRESS_DISABLE (unset/0)    -> set to 1 to silence
    progress_steps = int(os.environ.get("EVCN_PROGRESS_STEPS", "20"))
    progress_disabled = os.environ.get("EVCN_PROGRESS_DISABLE", "0") == "1"
    total_units = max(1, num_days * max(1, len(agents)))
    pipeline_start = time.monotonic()

    # v4: grid-reactive flags follow scenario YAML (no v3-style code-level disable).
    # The B1 / B4 comparison in v4 depends on YAML driving these flags.
    _grid_reactive_cfg = config_data.get("grid_reactive", {}) or {}
    _slack_capacity_mw = (PowerCase(config_data, base_load_profile_df).capacity_mw if config_data.get("network", {}).get("source") == "berlin" else sum(float(g["p_mw"]) for g in config_data["power"]["generators"] if g.get("is_slack", False)))
    config_data["_relay_state"] = RelayState(config=_grid_reactive_cfg, time_step_minutes=time_step_minutes)
    config_data["_shed_state"] = LoadSheddingState(config=_grid_reactive_cfg, slack_capacity_mw=float(_slack_capacity_mw or 40.0), time_step_minutes=time_step_minutes)

    # SHED-AWARE: load shed-schedule oracle if scenario declares it.
    _shed_oracle_src = config_data.get("shed_schedule_source")
    if _shed_oracle_src:
        try:
            _src_path = resolve_path(str(_shed_oracle_src), project_root())
            _src_df = pd.read_csv(_src_path)
            _tuples = []
            for _, row in _src_df.iterrows():
                day_i = int(row["day"])
                start = (day_i - 1) * 24.0 + float(row["hour_in_day"])
                end = start + float(row["shed_window_h"])
                _tuples.append((int(row["shed_district"]), float(start), float(end)))
            config_data["_shed_schedule_oracle"] = _tuples
            LOGGER.info("shed-schedule oracle loaded: %d windows from %s", len(_tuples), _src_path)
        except Exception as _exc:
            LOGGER.warning("shed-schedule oracle failed to load (%s): %s", _shed_oracle_src, _exc)

    # if scenario declares `warmup_snapshot.source_csv`, load initial SOCs.
    _warmup = config_data.get("warmup_snapshot") or {}
    if _warmup.get("source_csv"):
        try:
            _snap = pd.read_csv(resolve_path(_warmup["source_csv"], project_root()))
            _by_agent = {int(r["agent_id"]): float(r["initial_soc_percent"]) for _, r in _snap.iterrows()}
            applied = 0
            for a in agents:
                if int(a.agent_id) in _by_agent:
                    a.current_soc_percent = _by_agent[int(a.agent_id)]
                    applied += 1
            LOGGER.info("warmup: applied initial SOC from snapshot for %d agents", applied)
        except Exception as _exc:
            LOGGER.warning("warmup snapshot load failed (%s) — continuing with default initial SOC.", _exc)

    # ---- Resumable runner: restore state from checkpoint if requested ----
    start_day = 1
    paused_at_day: int | None = None
    if _resume_from_checkpoint and _checkpoint_dir is not None:
        ckpt = _load_latest_checkpoint(_checkpoint_dir)
        if ckpt is not None:
            agents = ckpt["agents"]
            station_queues = ckpt["station_queues"]
            station_end_times = ckpt["station_end_times"]
            node_queue_view = ckpt["node_queue_view"]
            config_data["_relay_state"] = ckpt["relay_state"]
            config_data["_shed_state"] = ckpt["shed_state"]
            af = ckpt["accumulated_frames"]
            trace_rows = af["trace_rows"]
            station_history_frames = af["station_history_frames"]
            aggregated_frames = af["aggregated_frames"]
            bus_voltage_frames = af["bus_voltage_frames"]
            line_loading_frames = af["line_loading_frames"]
            system_summary_frames = af["system_summary_frames"]
            daily_metric_rows = af["daily_metric_rows"]
            stranded_frames = af["stranded_frames"]
            deferred_frames = af["deferred_frames"]
            charging_event_frames = af["charging_event_frames"]
            recovery_action_frames = af.get("recovery_action_frames", [])
            agent_state_partition_rows = af["agent_state_partition_rows"]
            start_day = int(ckpt["day_completed"]) + 1
            LOGGER.info("Resuming from checkpoint: completed=day %s, next=day %s", ckpt["day_completed"], start_day)

    public_carryover_events_by_day: dict[int, list[dict]] = defaultdict(list)
    execution_mode = str(config_data.get('simulation', {}).get('execution_mode', 'legacy_daily'))
    if execution_mode not in {'legacy_daily', 'chronological'}:
        raise ValueError('simulation.execution_mode must be chronological or legacy_daily')
    from evcn.simulation import outage_response as _dev40_response
    _dev40_response.settings(config_data)  # validates the switch; heterogeneous needs chronological
    from evcn.charging import fis_27rule as _dev41_fis
    _dev41_fis.set_scenario_override(config_data.get("fis_27rule_override"))  # None = published FIS
    causal_results = None
    causal_grid = None
    if execution_mode == 'chronological':
        if _resume_from_checkpoint or _hot_swap_config_path is not None or _workers_within > 1:
            raise ValueError('Chronological execution requires one shared event runtime; legacy checkpoints/hot-swap/chunked workers cannot be replayed causally')
        if config_data.get('shed_schedule_source'):
            raise ValueError('Chronological grid controls cannot consume a future shed-schedule oracle')
        from evcn.simulation.causal_driver import run_causal_drivers
        causal_results, causal_grid, causal_runtime = run_causal_drivers(
            agents=agents, day_types=day_types, config=config_data, graph=graph,
            distance_lookup=distance_lookup, station_inventory=station_inventory,
            station_inventory_by_node=station_inventory_by_node, station_queues=station_queues,
            station_end_times=station_end_times, node_queue_view=node_queue_view,
            base_profile=base_load_profile_df, solve=_run_power_flow_with_fallback,
            seed=seed, power_load_weight=power_load_weight, results_root=results_root)

    for day in range(start_day, num_days + 1):
        LOGGER.info("Scenario %s day %s/%s", scenario_id, day, num_days)
        # ---- Hot-swap config (if a delta JSON exists in the run dir) ----
        if _hot_swap_config_path is not None:
            applied = _apply_hot_swap(config_data, _hot_swap_config_path)
            if applied:
                LOGGER.info("Hot-swap applied at start of day %s: %s", day, applied)
                # Rebuild charging_parameters merged view because override may have changed
                _override = config_data.get("charging_parameters_override", {})
                config_data["charging_parameters"] = {**_base_charging, **_override}
                # Drain the live config to avoid re-applying same delta next day
                _hot_swap_config_path.unlink()
        config_data["_current_day"] = int(day)
        day_type = day_types[day - 1]
        movement_events = []
        parking_events = []
        charging_events = []
        stranded_events = []
        deferred_events = []
        recovery_actions = []
        agent_timestep_state_rows = []
        carryover_charging_events = list(public_carryover_events_by_day.pop(int(day), []))
        for _queue in station_queues.values():
            _queue.reset_daily_statistics()
        station_end_times = {int(station_id): [] for station_id in station_queues}
        for event in carryover_charging_events:
            station_id = event.get("station_id")
            if station_id is None:
                continue
            station_id = int(station_id)
            if station_id not in station_end_times:
                continue
            end_time_h = float(event.get("end_time_h", 0.0))
            if end_time_h > 1e-9:
                station_end_times[station_id].append((0.0, end_time_h))
        for station_id, end_times in station_end_times.items():
            end_times.sort()
            if int(station_id) in station_queues:
                station_queues[int(station_id)].current_queue_length = len(end_times)
        day_start_station_end_times = {
            int(station_id): list(end_times)
            for station_id, end_times in station_end_times.items()
            if end_times
        }
        node_queue_view = _build_initial_node_queue_view(station_inventory_by_node)
        for node_id, stations in station_inventory_by_node.items():
            queue = node_queue_view.get(int(node_id))
            if queue is None:
                continue
            queue.current_queue_length = sum(
                int(station_queues[int(station["station_id"])].current_queue_length)
                for station in stations
            )

        if causal_results is None and day > 1 and reset_soc_each_day:
            for agent in agents:
                soc_rng = np.random.default_rng(seed + day * 7919 + int(agent.agent_id))
                agent.current_soc_percent = float(soc_rng.uniform(soc_low, soc_high))

        n_agents_today = max(1, len(agents))
        progress_batch = max(1, n_agents_today // max(1, progress_steps))
        day_started = time.monotonic()

        if causal_results is not None:
            if _trace_log is None and getattr(causal_runtime, '_spill_root', None):  # LAB-D: traces kept on disk, not as a list of dicts
                from evcn.simulation.spill import SpillLog as _SpillLog
                _trace_log = _SpillLog(Path(causal_runtime._spill_root).parent / '_lab_traces.pkl')
            for result in causal_results.pop(day, []):  # LAB-A: release the day's results
                (trace_rows if _trace_log is None else _trace_log).append(result['trace'])
                movement_events.extend(result.get('movement_events', []))  # LAB-C: kept on disk, rebuilt below per day
                parking_events.extend(result.get('parking_events', []))
                charging_events.extend(result['charging_events'])
                stranded_events.extend(result['stranded_events'])
                deferred_events.extend(result.get('deferred_events', []))
                recovery_actions.extend(result.get('recovery_actions', []))
                agent_timestep_state_rows.extend(result.get('agent_timestep_states', []))
        elif _workers_within > 1 and len(agents) >= _workers_within:
            # Layer-2 within-scenario chunked parallelism. See
            # src/evcn/simulation/parallel_within.py for semantics + bias docs.
            from evcn.simulation.parallel_within import run_chunked_day
            ordered_results, station_queues_merged, station_end_times_merged, node_queue_view_merged = \
                run_chunked_day(
                    agents=agents,
                    day=day,
                    day_type=day_type,
                    graph=graph,
                    distance_lookup=distance_lookup,
                    travel_time_lookup=graph.graph["travel_time_lookup"],
                    station_inventory_by_node=station_inventory_by_node,
                    station_queues=station_queues,
                    station_end_times=station_end_times,
                    node_queue_view=node_queue_view,
                    scenario_config=config_data,
                    seed=seed,
                    workers_within=int(_workers_within),
                )
            station_queues.update(station_queues_merged)
            station_end_times.clear()
            station_end_times.update(station_end_times_merged)
            node_queue_view.update(node_queue_view_merged)
            for result in ordered_results:
                trace_rows.append(result["trace"])
                movement_events.extend(result["movement_events"])
                parking_events.extend(result["parking_events"])
                charging_events.extend(result["charging_events"])
                stranded_events.extend(result["stranded_events"])
                deferred_events.extend(result.get("deferred_events", []))
                if result.get("recovery_actions"):
                    recovery_actions.extend(result["recovery_actions"])
                if observability_cfg.get("emit_agent_timestep_states", False):
                    agent_timestep_state_rows.extend(result["agent_timestep_states"])
            if not progress_disabled:
                elapsed = time.monotonic() - pipeline_start
                overall_frac = (day * n_agents_today) / total_units
                eta = (elapsed / max(overall_frac, 1e-9)) * (1.0 - overall_frac)
                print(
                    f"PROGRESS day={day}/{num_days} agent={n_agents_today}/{n_agents_today} "
                    f"day_pct=100.0% overall_pct={overall_frac*100:.1f}% "
                    f"elapsed={elapsed:.0f}s eta={eta:.0f}s "
                    f"[layer2 K={_workers_within}]",
                    flush=True,
                )
        else:
            for agent_idx, agent in enumerate(agents, start=1):
                agent_rng = np.random.default_rng(seed + day * 1_000_003 + int(agent.agent_id))
                result = process_agent_day(
                    agent=agent,
                    day=day,
                    day_type=day_type,
                    graph=graph,
                    distance_lookup=distance_lookup,
                    travel_time_lookup=graph.graph["travel_time_lookup"],
                    station_inventory_by_node=station_inventory_by_node,
                    node_queue_view=node_queue_view,
                    station_queues=station_queues,
                    station_end_times=station_end_times,
                    scenario_config=config_data,
                    rng=agent_rng,
                )
                trace_rows.append(result["trace"])
                movement_events.extend(result["movement_events"])
                parking_events.extend(result["parking_events"])
                charging_events.extend(result["charging_events"])
                stranded_events.extend(result["stranded_events"])
                deferred_events.extend(result.get("deferred_events", []))
                if result.get("recovery_actions"):
                    recovery_actions.extend(result["recovery_actions"])
                if observability_cfg.get("emit_agent_timestep_states", False):
                    agent_timestep_state_rows.extend(result["agent_timestep_states"])

                if (not progress_disabled
                        and (agent_idx % progress_batch == 0 or agent_idx == n_agents_today)):
                    day_frac = agent_idx / n_agents_today
                    overall_done = ((day - 1) * n_agents_today + agent_idx)
                    overall_frac = overall_done / total_units
                    elapsed = time.monotonic() - pipeline_start
                    eta = (elapsed / max(overall_frac, 1e-9)) * (1.0 - overall_frac)
                    print(
                        f"PROGRESS day={day}/{num_days} agent={agent_idx}/{n_agents_today} "
                        f"day_pct={day_frac*100:.1f}% overall_pct={overall_frac*100:.1f}% "
                        f"elapsed={elapsed:.0f}s eta={eta:.0f}s",
                        flush=True,
                    )

        if causal_results is None:
            charging_events, deferred_events, scheduler_soc_corrections = _enforce_public_station_capacity_schedule(
                charging_events=charging_events,
                deferred_events=deferred_events,
                station_inventory=station_inventory,
                charging_cfg=config_data["charging_parameters"],
                distance_lookup=distance_lookup,                                  
                travel_time_lookup=graph.graph["travel_time_lookup"],
                agent_capacity_by_id={int(a.agent_id): float(a.battery_capacity_kwh)
                                      for a in agents},                           
                initial_station_end_times=day_start_station_end_times,
                outage_config=config_data.get("outage"),
                agent_consumption_by_id=({int(a.agent_id):float(a.energy_consumption_kwh_100km)/100. for a in agents}
                    if config_data.get("network", {}).get("source") == "berlin" else None),
            )
            _apply_public_scheduler_soc_corrections(
                agents=agents,
                trace_rows=trace_rows,
                day=int(day),
                corrections=scheduler_soc_corrections,
            )

        charge_accounting_events = carryover_charging_events + charging_events
        if causal_results is not None:
            from evcn.simulation.causal_observation import calendar_intervals, iter_physical_states
            from evcn.observability.state_export import OrderedStateRows
            _day_services=causal_runtime.day_services(day)  # LAB-C: the day's records from disk (same rows, same order)
            charge_accounting_events=calendar_intervals(_day_services,day)
            movement_events=calendar_intervals(causal_runtime.day_movements(day),day)
            parking_events=calendar_intervals(causal_runtime.day_stationary(day),day)
            if observability_cfg.get('emit_agent_timestep_states',False):
                agent_timestep_state_rows=OrderedStateRows(iter_physical_states(causal_runtime,agents,day,day_type,time_step_minutes,config_data['outage']))
        if causal_results is None and day < num_days:
            for event in charge_accounting_events:
                tail = _public_carryover_tail_event(event, int(day) + 1)
                if tail is not None:
                    public_carryover_events_by_day[int(day) + 1].append(tail)

        if stranded_events:
            stranded_frames.append(pd.DataFrame(stranded_events))
        if deferred_events:
            deferred_frames.append(pd.DataFrame(deferred_events))
        if charging_events:
            charging_event_frames.append(pd.DataFrame(charging_events))
        if recovery_actions:
            recovery_action_frames.append(pd.DataFrame(recovery_actions))

        district_ids = sorted({int(a.get("district_id", a.get("district"))) for _, a in graph.nodes(data=True)})
        drive_counts = {district_id: [0.0] * time_bins_per_day for district_id in district_ids}
        park_counts = {district_id: [0.0] * time_bins_per_day for district_id in district_ids}
        charge_counts = {district_id: [0.0] * time_bins_per_day for district_id in district_ids}
        stranded_counts = {district_id: [0.0] * time_bins_per_day for district_id in district_ids}
        district_charge_load_mw = {district_id: [0.0] * time_bins_per_day for district_id in district_ids}

        _accumulate_movement_counts(movement_events, drive_counts, time_step_minutes, population_weight)
        _accumulate_interval_counts(parking_events, park_counts, time_step_minutes, weight=population_weight)
        _accumulate_interval_counts(charge_accounting_events, charge_counts, time_step_minutes, weight=population_weight)
        _accumulate_charge_loads(charge_accounting_events, district_charge_load_mw, time_step_minutes, power_load_weight)
        _accumulate_interval_counts(
            stranded_events,
            stranded_counts,
            time_step_minutes,
            point_events=True,
            weight=population_weight,
        )

        state_frame = build_state_count_frame(
            day=day,
            day_type=day_type,
            drive_counts=drive_counts,
            park_counts=park_counts,
            charge_counts=charge_counts,
            stranded_counts=stranded_counts,
        )
        if causal_results is not None:
            from evcn.qos.causal_metrics import build_causal_station_history_frame
            station_history_day = build_causal_station_history_frame(
                day=day, day_type=day_type,
                charging_requests=causal_runtime.iter_requests(),  # LAB-C
                service_segments=_day_services,
                station_inventory=station_inventory,
                time_bins_per_day=time_bins_per_day, time_step_minutes=time_step_minutes,
                population_weight=population_weight)
        else:
            station_history_day = _build_station_history_frame(
                day=day,
                day_type=day_type,
                charging_events=charge_accounting_events,
                deferred_events=deferred_events,
                station_inventory=station_inventory,
                time_bins_per_day=time_bins_per_day,
                time_step_minutes=time_step_minutes,
                population_weight=population_weight,
            )
        station_history_frames.append(station_history_day)
        district_station_metrics = aggregate_station_reports(station_history_day).drop(
            columns=["hour_of_day"],
            errors="ignore",
        )
        event_queue_metrics_day = _build_event_queue_metrics_frame(
            day=day,
            day_type=day_type,
            charging_events=charging_events,
            deferred_events=deferred_events,
            district_ids=district_ids,
            time_bins_per_day=time_bins_per_day,
            time_step_minutes=time_step_minutes,
            population_weight=population_weight,
            stranded_events=stranded_events,
        )

        if causal_results is not None:
            from evcn.qos.causal_metrics import build_causal_public_request_metrics
            public_requests = build_causal_public_request_metrics(
                day=day, charging_requests=causal_runtime.iter_requests(),  # LAB-C
                district_ids=district_ids, time_bins_per_day=time_bins_per_day,
                time_step_minutes=time_step_minutes, population_weight=population_weight)
            keys=['day','district_id','time_bin']
            event_queue_metrics_day=event_queue_metrics_day.drop(
                columns=[c for c in public_requests.columns if c not in keys],errors='ignore').merge(
                    public_requests,on=keys,how='left')
            # pre-submit rejections (predicted queue timeout, no time after queue, missed
            # parking window, drained reroute) never become runtime requests, so r_conn_evt does not count them. Count them per
            # district bin (generation day, bin of the rejection time, clamped to the day) and add r_conn over all attempts.
            # r_conn / r_conn_evt are unchanged.
            _pc={}
            for _e in deferred_events:
                if str(_e.get('failure_stage',''))!='pre_submit' or int(_e.get('day',-1))!=int(day):continue
                _tb=max(0,min(int(float(_e.get('time_h',0.0) or 0.0)*60.0//time_step_minutes),time_bins_per_day-1))
                _k=(int(_e.get('district_id',-1)),_tb);_pc[_k]=_pc.get(_k,0.0)+population_weight
            event_queue_metrics_day['pre_submit_rejections_evt']=[_pc.get((int(_d),int(_t)),0.0) for _d,_t in zip(event_queue_metrics_day['district_id'],event_queue_metrics_day['time_bin'])]
            _att=event_queue_metrics_day['charging_attempts_evt'].fillna(0.0)+event_queue_metrics_day['pre_submit_rejections_evt']
            event_queue_metrics_day['r_conn_all_attempts_censored']=(event_queue_metrics_day['charging_served_evt'].fillna(0.0)/_att).where(_att>0)
            event_queue_metrics_day['r_conn_all_attempts']=event_queue_metrics_day['r_conn_all_attempts_censored'].fillna(1.0)
        if causal_grid is not None:
            district_qos_day, bus_voltage_day, line_loading_day = causal_grid.day_frames(day, day_type)
        else:
            district_qos_day, bus_voltage_day, line_loading_day = _run_daily_power_flow(
                day=day,
                day_type=day_type,
                config_data=config_data,
                base_load_profile_df=base_load_profile_df,
                district_charge_load_mw=district_charge_load_mw,
                time_bins_per_day=time_bins_per_day,
                time_step_minutes=time_step_minutes,
            )
        district_qos_day = district_qos_day.drop(columns=["hour_of_day"], errors="ignore")
        bus_voltage_frames.append(bus_voltage_day)
        line_loading_frames.append(line_loading_day)

        merged_day = state_frame.merge(
            district_station_metrics,
            on=["district_id", "day", "day_type", "time_bin"],
            how="left",
        ).merge(
            district_qos_day,
            on=["district_id", "day", "day_type", "time_bin"],
            how="left",
        ).merge(
            event_queue_metrics_day,
            on=["district_id", "day", "day_type", "time_bin"],
            how="left",
        )
        if "r_conn" in merged_day.columns:
            merged_day["r_conn_model_proxy"] = merged_day["r_conn"]
        if "r_conn_evt" in merged_day.columns:
            # Canonical R_conn is the empirical success share of public charging
            # attempts. Erlang-B/C remain diagnostics in r_conn_erlang_*.
            merged_day["r_conn"] = merged_day["r_conn_evt"]
            merged_day["r_conn_success"] = merged_day["r_conn_evt"]
            if "r_conn_evt_censored" in merged_day.columns:  # NaN where a bin had no charging attempts
                merged_day["r_conn_censored"] = merged_day["r_conn_evt_censored"]
        # The canonical waiting time uses realized public waiting events,
        # including timed-out attempts capped by the configured queue timeout.
        # Retain the Erlang value separately as a diagnostic.
        if "queue_wait_mean_h_evt" in merged_day.columns:
            if "wt_h" in merged_day.columns:
                merged_day["wt_h_erlang_proxy"] = merged_day["wt_h"]
            merged_day["wt_h"] = pd.to_numeric(
                merged_day["queue_wait_mean_h_evt"], errors="coerce"
            ).replace([np.inf, -np.inf], np.nan).fillna(0.0)
            if "queue_wait_p95_h_evt" in merged_day.columns:
                merged_day["wt_h_p95"] = pd.to_numeric(
                    merged_day["queue_wait_p95_h_evt"], errors="coerce"
                ).replace([np.inf, -np.inf], np.nan).fillna(0.0)
            if "queue_wait_max_h_evt" in merged_day.columns:
                merged_day["wt_h_max"] = pd.to_numeric(
                    merged_day["queue_wait_max_h_evt"], errors="coerce"
                ).replace([np.inf, -np.inf], np.nan).fillna(0.0)
        # ===== end MERGED WT canonicalisation =====
        merged_day["hour_of_day"] = merged_day["time_bin"] * time_step_minutes / 60.0
        system_summary_day = _build_system_summary_frame(
            day=day,
            day_type=day_type,
            state_frame=state_frame,
            district_charge_load_mw=district_charge_load_mw,
            base_load_profile_df=base_load_profile_df,
            line_loading_day=line_loading_day,
            district_qos_day=district_qos_day,
            time_bins_per_day=time_bins_per_day,
            time_step_minutes=time_step_minutes,
            represented_population=represented_population,
            generation_capacity_mw=PowerCase(config_data, base_load_profile_df).capacity_mw,
        )
        merged_day = merged_day.merge(
            system_summary_day[
                [
                    "day",
                    "day_type",
                    "time_bin",
                    "tracked_population",
                    "represented_population",
                    "state_tracking_gap",
                    "state_tracking_gap_abs",
                ]
            ],
            on=["day", "day_type", "time_bin"],
            how="left",
        )
        merged_day["scenario_id"] = scenario_id
        merged_day["outage_duration_h"] = float(config_data["outage"].get("outage_duration_h", 0.0))
        merged_day["location_key"] = str(config_data.get("location_key", "baseline"))
        # ===== FIX M2 (2026-05-18) — stash this day's MEASURED
        # per-district grid state so the NEXT day's agent loop /
        # controllers act on it (feedback control) instead of
        # hardcoded constants. Peak utilisation/loading/voltage and
        # worst reliability are the stress the controller must react to.
        try:
            _nvd_col = ("nvd_abs" if "nvd_abs" in merged_day.columns
                        else ("nvd_delta" if "nvd_delta" in merged_day.columns else None))
            _rc_col = ("r_conn" if "r_conn" in merged_day.columns
                       else ("r_conn_evt" if "r_conn_evt" in merged_day.columns else None))
            _pq: dict[int, dict] = {}
            for _d, _g in merged_day.groupby("district_id"):
                _wt = pd.to_numeric(_g.get("wt_h"), errors="coerce").replace(
                    [np.inf, -np.inf], np.nan) if "wt_h" in _g.columns else None
                _pq[int(_d)] = {
                    "uf": float(pd.to_numeric(_g.get("uf"), errors="coerce").max()) if "uf" in _g.columns else 0.7,
                    "tlr": float(pd.to_numeric(_g.get("tlr"), errors="coerce").max()) if "tlr" in _g.columns else 0.7,
                    "nvd": float(pd.to_numeric(_g[_nvd_col], errors="coerce").abs().max()) if _nvd_col else 0.005,
                    "r_conn": float(pd.to_numeric(_g[_rc_col], errors="coerce").min()) if _rc_col else 1.0,
                    "wt_h": float(_wt.max()) if (_wt is not None and _wt.notna().any()) else 0.0,
                }
            config_data["_prev_district_qos"] = _pq
        except Exception as _exc:
            LOGGER.warning("M2 prev_qos stash failed (controllers fall back to nominal): %s", _exc)
        
        aggregated_frames.append(merged_day)
        system_summary_frames.append(system_summary_day)

        # ---- Adaptive recovery detector (Interpretation B, AND-of-5, 24h consecutive) ----
        # Tracks whether all 5 indicators (UF, R_Conn, TLR, NVD_Δ, WT) stay within
        # their thresholds for >= 24 continuous hours AFTER the outage ends. First
        # bin where this is satisfied is recorded as recovery_achieved_at_abs_h.
        # NaN bins are treated as "in range" (sparse-bin noise must not reset counter).
        # The detector ALWAYS runs (so the column is populated for every case);
        # Closed-loop controller coupling uses recovery_window_open.
        try:
            _recov_state = config_data.setdefault("_recovery_state", {
                "consecutive_in_range_bins": 0,
                "recovery_achieved_at_abs_h": None,
            })
            if _recov_state["recovery_achieved_at_abs_h"] is None:
                _outage_cfg = config_data.get("outage") or {}
                _outage_end_abs_h = ((int(_outage_cfg.get("injection_day", 1)) - 1) * 24.0
                                      + float(_outage_cfg.get("outage_start_hour", 0.0))
                                      + float(_outage_cfg.get("outage_duration_h", 0.0)))
                _thr = (config_data.get("recovery_thresholds") or {})
                _uf_max    = float(_thr.get("uf_max",         1.0))
                _rconn_min = float(_thr.get("r_conn_evt_min", 0.95))
                _tlr_max   = float(_thr.get("tlr_max",        1.0))
                _nvd_max   = float(_thr.get("nvd_delta_max",  0.03))
                _wt_max    = float(_thr.get("wt_max_h",       0.25))
                _bins_per_24h = int(round(24.0 / (float(time_step_minutes) / 60.0)))
                def _safe(val, default):
                    try:
                        v = float(val)
                        if math.isnan(v):
                            return default
                        return v
                    except Exception:
                        return default
                _uf = 0.0; _rc = 1.0; _tlr = 0.0; _nvd = 0.0; _wt = 0.0
                # Aggregation: user-side (UF, R_Conn, WT) -> mean across districts;
                # grid-side (TLR, NVD_Δ) -> max across grid elements.
                for _tb in sorted(merged_day["time_bin"].unique()):
                    _abs_h = (int(day) - 1) * 24.0 + float(_tb) * float(time_step_minutes) / 60.0
                    if _abs_h < _outage_end_abs_h:
                        _recov_state["consecutive_in_range_bins"] = 0
                        continue
                    _bin_rows = merged_day[merged_day["time_bin"] == _tb]
                    _uf  = _safe(_bin_rows["uf"].mean()        if "uf" in _bin_rows.columns        else None, 0.0)
                    _rc  = _safe(_bin_rows["r_conn"].mean()    if "r_conn" in _bin_rows.columns    else None, 1.0)
                    _tlr = _safe(_bin_rows["tlr"].max()        if "tlr" in _bin_rows.columns       else None, 0.0)
                    _nvd_col = ("nvd_delta" if "nvd_delta" in _bin_rows.columns
                                else ("nvd_abs" if "nvd_abs" in _bin_rows.columns else None))
                    _nvd = _safe(_bin_rows[_nvd_col].abs().max() if _nvd_col else None, 0.0)
                    _wt  = _safe(_bin_rows["wt_h"].mean()      if "wt_h" in _bin_rows.columns      else None, 0.0)
                    _in_range = (
                        _uf  <= _uf_max  and
                        _rc  >= _rconn_min and
                        _tlr <= _tlr_max and
                        _nvd <= _nvd_max and
                        _wt  <= _wt_max
                    )
                    if _in_range:
                        _recov_state["consecutive_in_range_bins"] += 1
                        if _recov_state["consecutive_in_range_bins"] >= _bins_per_24h:
                            _recov_state["recovery_achieved_at_abs_h"] = float(_abs_h)
                            LOGGER.info("Recovery achieved at day %s bin %s (abs_h=%.2f) — all 5 indicators in range for %s bins (24 h)",
                                        day, int(_tb), _abs_h, _bins_per_24h)
                            break
                    else:
                        _recov_state["consecutive_in_range_bins"] = 0
                LOGGER.info("Recovery detector EOD day=%s consecutive_bins=%s recovered_at=%s last_metrics=(uf=%.4f,rc=%.4f,tlr=%.4f,nvd=%.4f,wt=%.4f)",
                            day, _recov_state["consecutive_in_range_bins"],
                            _recov_state["recovery_achieved_at_abs_h"],
                            _uf, _rc, _tlr, _nvd, _wt)
        except Exception as _rexc:
            LOGGER.warning("Recovery detector failed at day %s: %s", day, _rexc)

        # Observability per-day tick. No-op if no observers are subscribed.
        try:
            _emit_event(_build_tick_event(
                run_id=_run_id,
                scenario_id=scenario_id,
                day=int(day),
                day_type=str(day_type),
                time_step_minutes=int(time_step_minutes),
                system_summary_day=system_summary_day,
                merged_day=merged_day,
                agents=agents,
                deferred_events_today=deferred_events,
            ))
        except Exception as _exc:
            LOGGER.debug("observability tick failed for day %s: %s", day, _exc)
        if observability_cfg.get("emit_agent_timestep_states", False):
            agent_state_partition_rows.append(
                _write_agent_timestep_state_partition(
                    results_root=results_root,
                    day=int(day),
                    rows=agent_timestep_state_rows,
                    compression=str(observability_cfg.get("agent_timestep_state_compression", "gzip")),
                )
            )
        daily_metric_rows.extend(
            _summarize_daily_metrics(
                merged_day,
                charging_events,
                scenario_id,
                config_data,
                population_weight,
            )
        )

        # ---- Resumable runner: end-of-day checkpoint + sentinel check ----
        if _checkpoint_dir is not None:
            try:
                _checkpoint_state(
                    day_completed=day,
                    agents=agents,
                    station_queues=station_queues,
                    station_end_times=station_end_times,
                    node_queue_view=node_queue_view,
                    relay_state=config_data["_relay_state"],
                    shed_state=config_data["_shed_state"],
                    accumulated_frames={
                        "trace_rows": trace_rows,
                        "station_history_frames": station_history_frames,
                        "aggregated_frames": aggregated_frames,
                        "bus_voltage_frames": bus_voltage_frames,
                        "line_loading_frames": line_loading_frames,
                        "system_summary_frames": system_summary_frames,
                        "daily_metric_rows": daily_metric_rows,
                        "stranded_frames": stranded_frames,
                        "deferred_frames": deferred_frames,
                        "charging_event_frames": charging_event_frames,
                        "recovery_action_frames": recovery_action_frames,
                        "agent_state_partition_rows": agent_state_partition_rows,
                    },
                    config_data_excerpt={
                        k: v for k, v in config_data.items()
                        if k in ("scenario_id", "location_key", "seed", "outage", "outage_behaviour")
                    },
                    checkpoint_dir=_checkpoint_dir,
                )
            except Exception as exc:
                LOGGER.warning("Checkpoint at day %s failed (%s); continuing.", day, exc)
        # Sentinel files
        if _checkpoint_dir is not None:
            stop_path = _checkpoint_dir.parent / "STOP"
            pause_path = _checkpoint_dir.parent / "PAUSE"
            if stop_path.exists():
                LOGGER.info("STOP sentinel detected at end of day %s — aborting without final CSVs.", day)
                return {"status": "stopped", "last_day_completed": str(day),
                        "checkpoint_dir": str(_checkpoint_dir)}
            if pause_path.exists():
                LOGGER.info("PAUSE sentinel detected at end of day %s — writing partial CSVs and exiting.", day)
                paused_at_day = day
                break

    if causal_results is not None:  # LAB-A: the causal runtime is not needed after the day loop
        _spill_root = getattr(causal_runtime, '_spill_root', None)
        causal_results = {}; causal_runtime = None; causal_grid = None
        if _spill_root:  # LAB-C: the run's temporary record files
            import shutil; shutil.rmtree(_spill_root, ignore_errors=True)
        _lab_drop_frames = True  # LAB-D
    else:
        _lab_drop_frames = False
        config_data.pop('_causal_runtime', None); config_data.pop('_route_registry', None)
        import gc; gc.collect()
    aggregated_metrics_df = pd.concat(aggregated_frames, ignore_index=True).sort_values(
        ["day", "district_id", "time_bin"]
    )
    if _lab_drop_frames: aggregated_frames.clear()  # LAB-D: per-day pieces are not needed after the concat
    # wire `simulation.warmup_days` to filter headline
    # metrics. Adds a boolean `headline` column = (day > warmup_days).
    # Downstream reports filter on `headline = True` to skip the warmup
    # transient. Backwards-compatible: if downstream code ignores the
    # column, every row is still present.
    _warmup_days = int(simulation_cfg.get("warmup_days", 0))
    aggregated_metrics_df["headline"] = aggregated_metrics_df["day"] > _warmup_days
    daily_metrics_df = pd.DataFrame(daily_metric_rows).sort_values(["district_id", "day"])
    daily_metrics_df["headline"] = daily_metrics_df["day"] > _warmup_days
    # Tipping is a headline result, so warmup days must not contribute to the
    # consecutive-day streak. Keep warmup rows in daily_metrics.csv, but mark
    # them explicitly as non-tipped and compute tipping_summary.csv from the
    # headline subset only.
    headline_mask = daily_metrics_df["headline"].astype(bool)
    warmup_daily_df = daily_metrics_df.loc[~headline_mask].copy()
    if not warmup_daily_df.empty:
        warmup_daily_df["tipped"] = False
        warmup_daily_df["trigger"] = ""
    headline_daily_df = compute_district_tipping_flags(daily_metrics_df.loc[headline_mask].copy())
    daily_metrics_df = pd.concat([warmup_daily_df, headline_daily_df], ignore_index=True).sort_values(
        ["district_id", "day"]
    )
    # Scenario-level recovery time (broadcast to every row of daily_metrics_df).
    # NaN if recovery never achieved within the simulation horizon.
    _rec_state = config_data.get("_recovery_state") or {}
    _rec_at = _rec_state.get("recovery_achieved_at_abs_h")
    daily_metrics_df["recovery_achieved_at_abs_h"] = float(_rec_at) if _rec_at is not None else float("nan")
    tipping_summary_df = extract_system_tipping_points(headline_daily_df)
    bus_voltages_df = pd.concat(bus_voltage_frames, ignore_index=True)
    line_loading_df = pd.concat(line_loading_frames, ignore_index=True)
    system_summary_df = pd.concat(system_summary_frames, ignore_index=True) if system_summary_frames else pd.DataFrame()
    station_history_df = pd.concat(station_history_frames, ignore_index=True) if station_history_frames else pd.DataFrame()
    if _lab_drop_frames:  # LAB-D
        bus_voltage_frames.clear(); line_loading_frames.clear(); system_summary_frames.clear(); station_history_frames.clear()
    if _trace_log is not None:  # LAB-D: same table as pd.DataFrame(trace_rows), built from disk column by column
        from evcn.simulation.spill import frame_like_pandas as _frame_like_pandas
        traces_df = _frame_like_pandas(lambda: iter(_trace_log)).sort_values(["day", "agent_id"]).reset_index(drop=True)
        _trace_log.close(); Path(_trace_log.path).unlink(missing_ok=True); _trace_log = None
    else:
        traces_df = pd.DataFrame(trace_rows).sort_values(["day", "agent_id"]).reset_index(drop=True)
    agent_state_manifest_df = pd.DataFrame(agent_state_partition_rows)
    stranded_df = (
        pd.concat(stranded_frames, ignore_index=True).sort_values(["day", "agent_id"])
        if stranded_frames
        else pd.DataFrame(columns=["agent_id", "day", "time_h", "district_id"])
    )
    deferred_df = (
        pd.concat(deferred_frames, ignore_index=True).sort_values(["day", "agent_id"])
        if deferred_frames
        else pd.DataFrame(columns=["agent_id", "day", "time_h", "district_id"])
    )
    charging_events_df = (
        pd.concat(charging_event_frames, ignore_index=True)
        if charging_event_frames
        else pd.DataFrame()
    )
    if _lab_drop_frames: charging_event_frames.clear(); stranded_frames.clear(); deferred_frames.clear()  # LAB-D
    recovery_actions_df = (
        pd.concat(recovery_action_frames, ignore_index=True)
        if recovery_action_frames
        else pd.DataFrame()
    )

    # energy-balance diagnostic. Build a soc-gain trace from charging events
    # (delta = soc_after - soc_before) × capacity and compare to delivered_kwh
    # per (day, time_bin). Raises if |residual_rel| > 1e-3 on any bin.
    energy_balance_df = _compute_energy_balance_frame(
        charging_events_df=charging_events_df,
        traces_df=traces_df,
        time_step_minutes=int(time_step_minutes),
        agent_capacity_by_id={int(a.agent_id): float(a.battery_capacity_kwh) for a in agents},
    )

    output_paths = _write_outputs(
        results_root=results_root,
        config_data=config_data,
        traces_df=traces_df,
        station_history_df=station_history_df,
        aggregated_metrics_df=aggregated_metrics_df,
        daily_metrics_df=daily_metrics_df,
        system_summary_df=system_summary_df,
        bus_voltages_df=bus_voltages_df,
        line_loading_df=line_loading_df,
        tipping_summary_df=tipping_summary_df,
        stranded_df=stranded_df,
        deferred_df=deferred_df,
        charging_events_df=charging_events_df,
        recovery_actions_df=recovery_actions_df,
        energy_balance_df=energy_balance_df,
        agent_state_manifest_df=agent_state_manifest_df,
    )
    if bool((config_data.get("observability") or {}).get("write_charging_episodes", False)):
        # Switch, default off: charging-episode tables written by the engine; hashed in run_metadata with the other CSVs.
        from evcn.qos.episode_export import write_episode_tables
        output_paths.update(write_episode_tables(results_root, int(config_data.get("simulation", {}).get("time_step_minutes", 30))))
    # Flush relay + shed event logs
    _rs = config_data.get("_relay_state")
    if _rs is not None and hasattr(_rs, "flush"):
        try: _rs.flush(results_root)
        except Exception as _exc: LOGGER.warning("relay flush failed: %s", _exc)
    _ss = config_data.get("_shed_state")
    if _ss is not None and hasattr(_ss, "flush"):
        try: _ss.flush(results_root)
        except Exception as _exc: LOGGER.warning("shed flush failed: %s", _exc)

    metadata_path = _write_run_metadata(
        results_root=results_root,
        config_data=config_data,
        output_paths=output_paths,
        source_hashes={
            "network_cache": _network_input_hash(config_data),
            "population_cache": sha256_file(resolve_path(config_data["population_cache"], project_root())),
            "tariff_source": sha256_file(resolve_path(config_data["charging_parameters"]["tariff_source"], project_root())),
            "base_load_profile_source": sha256_file(resolve_path(config_data["power"]["base_load_profile_source"], project_root())),
        },
    )
    output_paths["run_metadata_path"] = str(metadata_path)

    # Observability run_end event.
    try:
        _emit_event(_build_run_end_event(
            run_id=_run_id, scenario_id=scenario_id, status="ok", output_paths=output_paths,
        ))
    except Exception as _exc:
        LOGGER.debug("observability run_end failed: %s", _exc)
    return output_paths

def _materialize_runtime_config(config: dict | str | Path) -> dict:
    runtime_config = load_config_like(config)
    # Always merge scenario config over base to preserve required nested keys
    # when scenarios provide partial overrides (e.g., network.bpr only).
    base_cfg = load_config(resolve_path("config/base.yaml", project_root()))
    runtime_config = merge_dicts(base_cfg, runtime_config)
    runtime_config.setdefault("scenario_id", "ad_hoc")
    runtime_config.setdefault("seed", int(runtime_config.get("metadata", {}).get("seed", 42)))
    runtime_config.setdefault("results_dir", "data/results")
    runtime_config.setdefault("population_cache", "data/population_cache/population_35k_seed42.csv")
    runtime_config.setdefault("outage", {"enabled": False, "outage_districts": []})
    runtime_config.setdefault(
        "charging_policy",
        {"phase": "phase2", "partial_charge_alpha": 1.0, "hierarchy_enabled": True},
    )
    runtime_config.setdefault(
        "simulation",
        {"num_days": 14, "warmup_days": 3, "time_step_minutes": 30, "processes": 1},
    )
    runtime_config.setdefault(
        "observability",
        {
            "emit_agent_timestep_states": False,
            "agent_timestep_state_compression": "gzip",
        },
    )
    return runtime_config

def _enforce_sample_size_guard(config_data: dict) -> None:
    """Validate the configured population size against the selected run mode.

    Production runs must use the expected full fleet without sample scaling.
    Other modes apply their own sample-size and scaling checks; invalid settings
    raise ValueError before simulation starts.
    """
    run_mode = str(config_data.get("run_mode", "production"))
    config_sample = int(config_data.get("population_sample_size", 0))
    fleet_mult = float(config_data.get("fleet_multiplier", 1.0))
    expected_production = int(round(fleet_mult * PUBLICATION_SAMPLE_SIZE))
    is_berlin = str(config_data.get("case_study", config_data.get("network", {}).get("source", ""))).lower() == "berlin"
    if is_berlin and run_mode == "production":
        expected_production = int(config_data.get("berlin_expected_population_size", 0))
        if expected_production <= 0:
            raise ValueError("Berlin production requires an explicit positive berlin_expected_population_size from the input population manifest.")
    scale_flag = bool(config_data.get("scale_sample_to_population", False))

    if run_mode == "production":
        if scale_flag:
            raise ValueError(
                "production runs must use true full fleet "
                "(scale_sample_to_population: false). Sample scaling is a "
                "smoke-mode affordance only."
            )
        if config_sample != expected_production:
            raise ValueError(
                f"production population_sample_size={config_sample} does not match "
                f"true-fleet target {expected_production}. Set population_sample_size: {expected_production} "
                f"in the scenario YAML, or switch to run_mode: smoke for iteration."
            )
    elif run_mode == "smoke":
        if config_sample < SMOKE_FLOOR and not bool(config_data.get("allow_small_sample", False)):
            raise ValueError(
                f"smoke sample {config_sample} is below floor {SMOKE_FLOOR}. "
                f"Set allow_small_sample: true to override (debug only)."
            )
    else:
        raise ValueError(f"unknown run_mode={run_mode!r}; expected 'production' or 'smoke'.")

def _validate_runtime_config(config_data: dict) -> None:
    simulation_cfg = config_data.get("simulation", {})
    outage_cfg = config_data.get("outage", {})
    num_days = int(simulation_cfg.get("num_days", 0))
    injection_day = int(outage_cfg.get("injection_day", 0))
    if bool(outage_cfg.get("enabled", False)) and num_days < injection_day:
        raise ValueError(
            f"Scenario {config_data.get('scenario_id', 'unknown')} simulates only {num_days} day(s) "
            f"but the outage starts on day {injection_day}; this run would never reach the outage."
        )
    if bool(config_data.get("scale_sample_to_population", False)) and "scale_power_loads" not in config_data:
        config_data["scale_power_loads"] = True
        LOGGER.warning(
            "scale_sample_to_population=True without an explicit scale_power_loads value; defaulting scale_power_loads=True."
        )
    elif bool(config_data.get("scale_sample_to_population", False)) and not bool(config_data.get("scale_power_loads", False)):
        LOGGER.warning(
            "scale_sample_to_population=True with scale_power_loads=False will understate grid impacts and can invalidate NVD comparisons."
        )

def _load_population_frame(config_data: dict, seed: int) -> tuple[pd.DataFrame, int]:
    population_path = resolve_path(config_data["population_cache"], project_root())
    population_df = pd.read_csv(population_path)
    original_population_size = len(population_df)
    sample_size = config_data.get("population_sample_size")
    if sample_size is None or int(sample_size) >= len(population_df):
        sampled = population_df.sort_values("agent_id").reset_index(drop=True)
    else:
        sampled = population_df.sample(n=int(sample_size), random_state=seed).sort_values("agent_id").reset_index(drop=True)
    fleet_multiplier = float(config_data.get("fleet_multiplier", 1.0))
    if not math.isclose(fleet_multiplier, 1.0, abs_tol=1e-12):
        scaled_size = max(1, int(round(len(sampled) * fleet_multiplier)))
        sampled = sampled.sample(n=scaled_size, replace=fleet_multiplier > 1.0, random_state=seed).reset_index(drop=True)
        sampled["agent_id"] = np.arange(1, len(sampled) + 1, dtype=int)
    return sampled, original_population_size

def _build_agent_states(population_df: pd.DataFrame, config_data: dict) -> list[EVAgentState]:
    policy = config_data.get("charging_policy", {})
    legacy_battery = policy.get("legacy_uniform_battery_kwh")
    legacy_power = policy.get("legacy_uniform_charge_power_kw")
    states = [
        EVAgentState.from_record(
            row,
            legacy_uniform_battery_kwh=legacy_battery,
            legacy_uniform_dc_power_kw=legacy_power,
        )
        for _, row in population_df.iterrows()
    ]
    if "home_access_uniform" in config_data:
        rng = np.random.default_rng(int(config_data["seed"]))
        home_access = float(config_data["home_access_uniform"])
        for state in states:
            state.has_home_charging = bool(rng.random() < home_access)
    if "work_access_uniform" in config_data:
        rng_w = np.random.default_rng(int(config_data["seed"]) + 17389)
        work_access = float(config_data["work_access_uniform"])
        for state in states:
            state.has_work_charging = bool(rng_w.random() < work_access)
    # per-scenario override of home-charging trigger distribution.
    # `agent_overrides.home_charging_trigger_soc_percent` may be a scalar
    # (constant for all agents) or a dict {mean, std, min, max} (truncnorm
    # sampled per agent at scenario load time). Without this knob the runtime
    # falls back to whatever is in the population cache (all-70 % in P1, see
    # CHARGING_LOGIC_AUDIT §7).
    overrides = config_data.get("agent_overrides", {})
    trigger_spec = overrides.get("home_charging_trigger_soc_percent")
    if trigger_spec is not None:
        if isinstance(trigger_spec, (int, float)):
            for state in states:
                state.home_charging_trigger_soc_percent = float(trigger_spec)
        elif isinstance(trigger_spec, dict):
            rng = np.random.default_rng(int(config_data["seed"]) + 7919)
            mean = float(trigger_spec.get("mean", 50.0))
            std = float(trigger_spec.get("std", 8.0))
            lo = float(trigger_spec.get("min", 30.0))
            hi = float(trigger_spec.get("max", 70.0))
            for state in states:
                # Simple rejection sampling for truncated normal — N is small (≤ 35k).
                while True:
                    candidate = float(rng.normal(mean, std))
                    if lo <= candidate <= hi:
                        state.home_charging_trigger_soc_percent = candidate
                        break
    return states

def _build_station_inventory(stations_df: pd.DataFrame, config_data: dict, seed: int) -> pd.DataFrame:
    charging_cfg = load_config(resolve_path("config/charging.yaml", project_root()))["charging"]
    tariff_df = pd.read_csv(resolve_path(charging_cfg["tariff_source"], project_root()), comment="#")
    tariff_lookup = dict(zip(tariff_df["charger_type"], tariff_df["tariff_eur_per_kwh"]))
    # scenario YAML can override the DC charger-power mix via
    # charging_parameters_override.public_dc_share_by_power_kw. Without this,
    # the override would be silently ignored at inventory-build time because
    # the charging.yaml cache is read directly here.
    _shares_src = (
        config_data.get("charging_parameters_override", {})
        .get("public_dc_share_by_power_kw")
        or charging_cfg["public_dc_share_by_power_kw"]
    )
    shares = {
        int(power_kw): float(share)
        for power_kw, share in _shares_src.items()
    }
    sorted_powers = sorted(shares)
    records = stations_df.sort_values("station_id").to_dict("records")
    if str(config_data.get("network", {}).get("source", "")) == "berlin":
        if "power_kw" not in stations_df or (stations_df["power_kw"] <= 0).any():
            raise ValueError("Berlin stations require recorded positive power_kw values")
        return pd.DataFrame([{**row, "power_kw": float(row["power_kw"]), "tariff_eur_per_kwh": _tariff_for_station_power(float(row["power_kw"]), row, tariff_lookup)} for row in records])
    assignment = _assign_station_power_classes(len(records), shares, seed)
    rows = []
    for row, power_kw in zip(records, assignment):
        rows.append(
            {
                **row,
                "power_kw": int(power_kw),
                "tariff_eur_per_kwh": float(tariff_lookup[f"public_dc_{int(power_kw)}kw"]),
            }
        )
    return pd.DataFrame(rows).sort_values("station_id").reset_index(drop=True)

def _assign_station_power_classes(num_stations: int, shares: dict[int, float], seed: int) -> list[int]:
    rng = np.random.default_rng(seed)
    ordered_powers = sorted(shares)
    counts = {}
    remaining = num_stations
    for power_kw in ordered_powers[:-1]:
        counts[power_kw] = int(round(num_stations * shares[power_kw]))
        remaining -= counts[power_kw]
    counts[ordered_powers[-1]] = remaining
    assignments = []
    for power_kw in ordered_powers:
        assignments.extend([int(power_kw)] * int(counts[power_kw]))
    rng.shuffle(assignments)
    return assignments

def _group_station_inventory_by_node(station_inventory: pd.DataFrame) -> dict[int, list[dict]]:
    grouped = {}
    for node, group in station_inventory.groupby("node", sort=True):
        grouped[int(node)] = group.sort_values("station_id").to_dict("records")
    return grouped

def _build_initial_node_queue_view(station_inventory_by_node: dict[int, list[dict]]) -> dict[int, StationQueue]:
    node_queue_view = {}
    for node_id, stations in station_inventory_by_node.items():
        total_chargers = sum(int(station["num_chargers"]) for station in stations)
        node_queue_view[int(node_id)] = StationQueue(
            station_id=int(node_id),
            node_id=int(node_id),
            num_chargers=int(total_chargers),
            arrival_rate_per_h=0.0,
            service_rate_per_h=1.0,
        )
    return node_queue_view

def _accumulate_interval_counts(
    events: list[dict],
    district_counts: dict[int, list[float]],
    time_step_minutes: int,
    point_events: bool = False,
    weight: float = 1.0,
) -> None:
    for event in events:
        district_id = int(event["district_id"])
        target = district_counts[district_id]
        n_bins = len(target)
        if point_events:
            time_bin = hour_to_time_bin(float(event["time_h"]), time_step_minutes)
            if 0 <= time_bin < n_bins:
                target[time_bin] += float(weight)
            continue
        for time_bin, overlap_fraction in _iter_bin_overlap_fractions(
            start_time_h=float(event["start_time_h"]),
            end_time_h=float(event["end_time_h"]),
            time_step_minutes=int(time_step_minutes),
        ):
            # 2026-05-18: with the cross-midnight charge fix a
            # session can legitimately end after hour 24.0. This day-
            # decomposed accumulator only holds `time_bins_per_day` bins;
            # the in-day portion (time_bin < n_bins) is counted here, the
            # post-midnight tail is intentionally NOT carried into this
            # independent day's per-bin arrays (same philosophy as the
            # existing retroactive overnight_home_charge; energy/SoC is
            # already fully credited in agent_day). See OPTION1_DESIGN.md.
            if 0 <= time_bin < n_bins:
                target[time_bin] += float(weight) * float(overlap_fraction)

def _accumulate_movement_counts(
    movement_events: list[dict],
    drive_counts: dict[int, list[float]],
    time_step_minutes: int,
    weight: float = 1.0,
) -> None:
    for event in movement_events:
        district_id = int(event["destination_district"])
        target = drive_counts[district_id]
        n_bins = len(target)
        for time_bin, overlap_fraction in _iter_bin_overlap_fractions(
            start_time_h=float(event["start_time_h"]),
            end_time_h=float(event["end_time_h"]),
            time_step_minutes=int(time_step_minutes),
        ):
            # 2026-05-18: bound to the day horizon (see
            # _accumulate_interval_counts / OPTION1_DESIGN.md).
            if 0 <= time_bin < n_bins:
                target[time_bin] += float(weight) * float(overlap_fraction)

def _accumulate_charge_loads(
    charging_events: list[dict],
    district_charge_load_mw: dict[int, list[float]],
    time_step_minutes: int,
    weight: float = 1.0,
) -> None:
    for event in charging_events:
        district_id = int(event["district_id"])
        target = district_charge_load_mw[district_id]
        n_bins = len(target)
        for time_bin, overlap_fraction in _iter_bin_overlap_fractions(
            start_time_h=float(event["start_time_h"]),
            end_time_h=float(event["end_time_h"]),
            time_step_minutes=int(time_step_minutes),
        ):
            # 2026-05-18: bound grid charge-load accounting to the
            # day horizon; post-midnight tail not carried into this
            # independent day's power flow (see OPTION1_DESIGN.md §45-53).
            if not (0 <= time_bin < n_bins):
                continue
            target[time_bin] += (
                float(weight)
                * float(event["grid_power_kw"] if "grid_power_kw" in event else event["power_kw"])
                / 1000.0
                * float(overlap_fraction)
            )

def _public_carryover_tail_event(event: dict, next_day: int) -> dict | None:
    """Return the next-day public charging tail when a session crosses midnight."""
    if event.get("location_kind") != "public" or event.get("station_id") is None:
        return None
    try:
        end_time_h = float(event.get("end_time_h", 0.0))
    except (TypeError, ValueError):
        return None
    tail_end_h = end_time_h - 24.0
    if tail_end_h <= 1e-9:
        return None
    tail = dict(event)
    tail["day"] = int(next_day)
    tail["requested_start_time_h"] = -1.0
    tail["service_start_time_h"] = 0.0
    tail["start_time_h"] = 0.0
    tail["end_time_h"] = float(tail_end_h)
    tail["queue_wait_h"] = 0.0
    tail["available_charge_window_h"] = float(tail_end_h)
    tail["carryover_from_previous_day"] = True
    tail["carried_from_day"] = int(event.get("day", int(next_day) - 1))
    return tail


def _enforce_public_station_capacity_schedule(
    charging_events: list[dict],
    deferred_events: list[dict],
    station_inventory: pd.DataFrame,
    charging_cfg: dict,
    distance_lookup: dict | None = None,        # FIX C v2: reachability gate
    travel_time_lookup: dict | None = None,
    agent_capacity_by_id: dict | None = None,   # FIX C v2: SoC->range gate
    initial_station_end_times: dict[int, list[float]] | None = None,
    outage_config: dict | None = None,
    agent_consumption_by_id: dict[int, float] | None = None,
) -> tuple[list[dict], list[dict], dict[int, dict[str, float]]]:
    """Make public charging sessions physically valid before metrics.

    The agent loop is agent-ordered, not request-time ordered. This pass sorts
    public charging attempts by requested time and applies a deterministic
    per-station charger scheduler before state counts, grid loads, and QoS
    metrics are computed.
    """
    if not charging_events:
        return charging_events, deferred_events, {}

    station_caps = {
        int(row["station_id"]): int(row["num_chargers"])
        for _, row in station_inventory.iterrows()
    }
    station_rows = {
        int(row["station_id"]): row.to_dict()
        for _, row in station_inventory.iterrows()
    }
    stations_by_district: dict[int, list[int]] = defaultdict(list)
    for station_id, row in station_rows.items():
        stations_by_district[int(row["district_id"])].append(int(station_id))
    station_next_free: dict[int, list[float]] = defaultdict(list)
    if initial_station_end_times:
        for station_id, end_times in initial_station_end_times.items():
            active: list[float] = []
            for reservation in end_times:
                try:
                    end_time = reservation[1] if isinstance(reservation, (tuple, list)) and len(reservation) >= 2 else reservation
                    end_h = float(end_time)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(end_h) and end_h > 1e-9:
                    active.append(end_h)
            if active:
                heapq.heapify(active)
                station_next_free[int(station_id)] = active
    non_public: list[dict] = []
    public: list[tuple[tuple[float, float, int, int], dict]] = []
    for index, event in enumerate(charging_events):
        if event.get("location_kind") == "public" and event.get("station_id") is not None:
            request_h = float(event.get("requested_start_time_h", event.get("start_time_h", 0.0)))
            # SoC-PRIORITY QUEUE ORDERING:
            # within the same requested-time bin the most-depleted EV
            # (lowest SoC) gets the scarce port first — realistic triage,
            # NO controller. Replaces the arbitrary agent_id tiebreak.
            # Non-finite/missing SoC -> sent last (no priority).
            _soc_raw = event.get("soc_before_charge_percent")
            try:
                _soc_pri = float(_soc_raw)
                if not math.isfinite(_soc_pri):
                    _soc_pri = 1e9
            except (TypeError, ValueError):
                _soc_pri = 1e9
            public.append((
                (request_h, _soc_pri, int(event.get("agent_id", index)), index),
                dict(event),
            ))
        else:
            non_public.append(event)
    if not public:
        return charging_events, deferred_events, {}

    min_public_energy_kwh = float(
        charging_cfg.get(
            "public_min_charge_energy_kwh",
            charging_cfg.get("min_charge_energy_kwh", 0.0),
        )
    )
    default_queue_wait_max_h = float(charging_cfg.get("queue_wait_max_h", 0.25))
    adjusted_public: list[dict] = []
    extra_deferred: list[dict] = []
    soc_corrections: dict[int, dict[str, float]] = defaultdict(
        lambda: {
            "energy_kwh": 0.0,
            "soc_percent": 0.0,
            "reroute_distance_km": 0.0,
            "reroute_energy_kwh": 0.0,
            "physical_reroute_h": 0.0,
        }
    )

    def finite_or_default(value, default: float) -> float:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return float(default)
        return out if math.isfinite(out) else float(default)

    def record_soc_correction(
        event: dict,
        delivered_energy_kwh: float,
        delivered_soc_after_percent: float | None = None,
    ) -> None:
        try:
            agent_id = int(event.get("agent_id", -1))
        except (TypeError, ValueError):
            return
        if agent_id < 0:
            return

        original_energy_kwh = finite_or_default(event.get("energy_kwh"), 0.0)
        delivered_energy_kwh = max(0.0, finite_or_default(delivered_energy_kwh, 0.0))
        removed_energy_kwh = max(0.0, original_energy_kwh - delivered_energy_kwh)

        soc_before = finite_or_default(event.get("soc_before_charge_percent"), float("nan"))
        soc_after_old = finite_or_default(event.get("soc_after_charge_percent"), float("nan"))
        if delivered_soc_after_percent is None:
            battery_kwh = finite_or_default((agent_capacity_by_id or {}).get(agent_id), float("nan"))
            if math.isfinite(soc_before) and math.isfinite(battery_kwh) and battery_kwh > 0.0:
                delivered_soc_after_percent = soc_before + 100.0 * delivered_energy_kwh / battery_kwh
        delivered_soc_after = finite_or_default(delivered_soc_after_percent, float("nan"))

        removed_soc_percent = 0.0
        if math.isfinite(soc_after_old) and math.isfinite(delivered_soc_after):
            removed_soc_percent = max(0.0, soc_after_old - delivered_soc_after)
        elif removed_energy_kwh > 0.0:
            battery_kwh = finite_or_default((agent_capacity_by_id or {}).get(agent_id), float("nan"))
            if math.isfinite(battery_kwh) and battery_kwh > 0.0:
                removed_soc_percent = 100.0 * removed_energy_kwh / battery_kwh

        if removed_energy_kwh <= 1e-9 and removed_soc_percent <= 1e-9:
            return
        soc_corrections[agent_id]["energy_kwh"] += float(removed_energy_kwh)
        soc_corrections[agent_id]["soc_percent"] += float(removed_soc_percent)

    def record_physical_reroute_correction(event: dict) -> None:
        try:
            agent_id = int(event.get("agent_id", -1))
        except (TypeError, ValueError):
            return
        if agent_id < 0:
            return
        soc_corrections[agent_id]["reroute_distance_km"] += max(
            0.0, finite_or_default(event.get("scheduler_reroute_distance_km"), 0.0)
        )
        soc_corrections[agent_id]["reroute_energy_kwh"] += max(
            0.0, finite_or_default(event.get("scheduler_reroute_energy_kwh"), 0.0)
        )
        soc_corrections[agent_id]["physical_reroute_h"] += max(
            0.0, finite_or_default(event.get("scheduler_physical_reroute_h"), 0.0)
        )

    def defer_from_event(
        event: dict,
        reason: str,
        wait_h: float,
        service_start_h: float,
        active_at_arrival: int,
        cap: int,
    ) -> dict:
        request_h = float(event.get("requested_start_time_h", event.get("start_time_h", 0.0)))
        out = {
            "agent_id": int(event.get("agent_id", -1)),
            "day": int(event.get("day", 0)),
            "time_h": request_h,
            "requested_start_time_h": request_h,
            "service_start_time_h": float(service_start_h),
            "station_arrival_time_h": float(event.get("station_arrival_time_h", request_h)),
            "district_id": int(event.get("district_id", -1)),
            "node_id": int(event.get("node", -1)) if event.get("node") is not None else -1,
            "station_id": int(event.get("station_id", -1)),
            "location_label": "public_capacity_scheduler",
            "reason": str(reason),
            "soc_percent": float(event.get("soc_before_charge_percent", float("nan"))),
            "queue_wait_h": float(wait_h),
            "queue_wait_max_h": finite_or_default(event.get("queue_wait_max_h"), default_queue_wait_max_h),
            "active_sessions_at_arrival": int(active_at_arrival),
            "occupied_ports_at_arrival": int(min(active_at_arrival, cap)),
            "queue_length_at_arrival": int(max(0, active_at_arrival - cap)),
            "num_chargers_at_station": int(cap),
        }
        for key in (
            "original_station_id", "original_node", "original_station_district",
            "final_station_id", "final_node", "final_station_district",
            "reroute_tier", "reroute_distance_km", "reroute_travel_time_h",
            "same_node_station_transfer_time_h", "physical_reroute_h",
            "reroute_soc_drain_percent", "reroute_energy_kwh",
            "reroute_distance_imputed", "scheduler_reroute_tier",
            "scheduler_reroute_distance_km", "scheduler_reroute_travel_time_h",
            "scheduler_same_node_station_transfer_time_h",
            "scheduler_physical_reroute_h", "scheduler_reroute_soc_drain_percent",
            "scheduler_reroute_energy_kwh",
        ):
            if key in event:
                out[key] = event[key]
        return out

    for _, event in sorted(public, key=lambda item: item[0]):
        station_id = int(event["station_id"])
        request_h = float(event.get("requested_start_time_h", event.get("start_time_h", 0.0)))
        original_start_h = float(event.get("start_time_h", event.get("service_start_time_h", request_h)))
        original_end_h = float(event.get("end_time_h", original_start_h))
        original_duration_h = max(0.0, original_end_h - original_start_h)
        if original_duration_h <= 1e-9:
            continue
        queue_wait_max_h = finite_or_default(event.get("queue_wait_max_h"), default_queue_wait_max_h)
        available_window_h = finite_or_default(
            event.get("available_charge_window_h"),
            max(0.0, 24.0 - original_start_h),
        )
        # 2026-05-18: the public capacity scheduler is a SECOND
        # clamp the original design spec missed. `available_charge_window_h`
        # on the event is now the agent's TRUE (un-truncated) parking
        # window (agent_day.py:2092/2263), so the parking deadline must be
        # the real one, not min(24.0,...). Without this, public sessions
        # (the bulk of outage demand) would still be truncated at midnight
        # and still emit spurious `no_time_after_queue`. See OPTION1_DESIGN.md.
        parking_deadline_h = original_start_h + available_window_h
        event_station_arrival_h = finite_or_default(
            event.get("station_arrival_time_h"),
            request_h + max(0.0, finite_or_default(event.get("physical_reroute_h"), 0.0)),
        )
        base_station_arrival_h = max(float(request_h), float(event_station_arrival_h))

        def evaluate_candidate(candidate_station_id: int, request_time_h: float | None = None) -> dict:
            effective_request_h = float(base_station_arrival_h if request_time_h is None else request_time_h)
            cap = max(1, int(station_caps.get(candidate_station_id, event.get("num_chargers_at_station", 1))))
            heap = station_next_free[candidate_station_id]
            while heap and heap[0] <= effective_request_h + 1e-9:
                heapq.heappop(heap)
            active_at_arrival = len(heap)
            service_start_h = effective_request_h if active_at_arrival < cap else max(effective_request_h, float(heap[0]))
            queue_wait_h = max(0.0, service_start_h - effective_request_h)
            actual_duration_h = min(original_duration_h, max(0.0, parking_deadline_h - service_start_h))
            actual_duration_h = available_service_window(
                int(event.get("day", 1)), service_start_h, actual_duration_h,
                int(station_rows.get(candidate_station_id, {}).get("district_id", event.get("district_id", -1))),
                outage_config,
            )
            scale = min(1.0, actual_duration_h / max(1e-9, original_duration_h)) if actual_duration_h > 0.0 else 0.0
            energy_kwh = float(event.get("energy_kwh", 0.0)) * scale
            if queue_wait_h > queue_wait_max_h + 1e-9:
                reason = "queue_timeout"
                feasible = False
            elif service_start_h >= parking_deadline_h - 1e-9 or actual_duration_h <= 1e-9:
                reason = "no_time_after_queue"
                feasible = False
            elif energy_kwh < min_public_energy_kwh - 1e-9:
                reason = "no_time_after_queue"
                feasible = False
            else:
                reason = ""
                feasible = True
            return {
                "station_id": int(candidate_station_id),
                "cap": int(cap),
                "active_at_arrival": int(active_at_arrival),
                "service_start_h": float(service_start_h),
                "queue_wait_h": float(queue_wait_h),
                "actual_duration_h": float(actual_duration_h),
                "scale": float(scale),
                "energy_kwh": float(energy_kwh),
                "reason": reason,
                "feasible": bool(feasible),
            }

        chosen = evaluate_candidate(station_id)
        
        # Relocate to a healthy REACHABLE station instead of stacking.
        # Trigger: chosen infeasible OR (feasible but realized queue
        # wait > the accepted 15-min threshold = queue_wait_max_h). An
        # alternative is taken only if the EV can physically REACH it on
        # remaining SoC (battery/range gate) and it is materially
        # better; otherwise a low-SoC / unreachable EV stays and waits
        # up to its SoC-band tolerance (existing feasible path) and only
        # genuinely fails (queue_timeout) if it still cannot charge.
        # Locality preferred (same district first) then cross-district,
        # any power tier (slower-but-free > no charge).
        # INSTANT REROUTE: relocate the
        # MOMENT a chosen station is occupied/over-wait, not after the
        # 15-min tolerance. _reloc_h=0 -> any positive realized queue
        # wait triggers relocation. The SoC/_reachable gate below is
        # UNCHANGED (low-SoC / unreachable EVs still wait, by design).
        # Configurable knob; default 0.0 = instant.
        _reloc_h = float(charging_cfg.get("instant_reroute_threshold_h", 0.0))
        _need_reloc = (not chosen["feasible"]) or (
            float(chosen["queue_wait_h"]) > _reloc_h + 1e-9)
        if _need_reloc:
            district_id = int(event.get("district_id", -1))
            _cons = float((agent_consumption_by_id or {}).get(int(event.get("agent_id", -1)), charging_cfg.get("mean_consumption_kwh_per_km", 0.18)))
            _soc = float(event.get("soc_before_charge_percent", float("nan")))
            _batt = float((agent_capacity_by_id or {}).get(
                int(event.get("agent_id", -1)), float("nan")))
            _ev_node = int(event.get("node", -1))
            if np.isfinite(_soc) and np.isfinite(_batt) and _cons > 0:
                _range_km = max(0.0, (_soc / 100.0) * _batt / _cons)
            else:
                _range_km = None
            def _reachable(alt_sid):
                exact_access = get_access(charging_cfg)
                if exact_access is not None:
                    route = exact_access.route_between_sites(station_id, int(alt_sid))
                    return math.isfinite(route.distance_km) and _range_km is not None and route.distance_km <= 0.5 * _range_km
                # no reachability data -> permit only when chosen is
                # already infeasible (failing anyway); a feasible EV
                # stays put rather than be sent an unknown distance.
                if distance_lookup is None or _range_km is None:
                    return not chosen["feasible"]
                _an = int(station_rows.get(int(alt_sid), {}).get("node", -1))
                _d = distance_lookup.get((_ev_node, _an))
                if _d is None:
                    _d = distance_lookup.get((_an, _ev_node))
                if _an != _ev_node and travel_time_lookup is not None:
                    _t = travel_time_lookup.get((_ev_node, _an))
                    if _t is None:
                        _t = travel_time_lookup.get((_an, _ev_node))
                    if _t is None:
                        return False
                return (_d is not None) and (float(_d) <= 0.5 * _range_km)
            _same = list(stations_by_district.get(district_id, []))
            _other = [s for d, ss in stations_by_district.items()
                      if int(d) != district_id for s in ss]
            alternatives = []
            for alt_station_id in _same + _other:
                if int(alt_station_id) == station_id:
                    continue
                if not _reachable(alt_station_id):
                    continue
                alt_row = station_rows.get(int(alt_station_id), {})
                _alt_dist = int(alt_row.get("district_id", -999))
                alt = evaluate_candidate(int(alt_station_id))
                if alt["feasible"]:
                    alternatives.append((
                        0 if _alt_dist == district_id else 1,
                        float(alt["queue_wait_h"]),
                        float(alt["active_at_arrival"]) / max(1.0, float(alt["cap"])),
                        int(alt_station_id),
                        alt,
                    ))
            _best = min(alternatives, key=lambda it: it[:4])[4] if alternatives else None
            if not chosen["feasible"]:
                if _best is not None:
                    chosen = _best
                else:
                    record_soc_correction(
                        event,
                        delivered_energy_kwh=0.0,
                        delivered_soc_after_percent=event.get("soc_before_charge_percent"),
                    )
                    extra_deferred.append(
                        defer_from_event(
                            event,
                            str(chosen["reason"] or "queue_timeout"),
                            float(chosen["queue_wait_h"]),
                            float(chosen["service_start_h"]),
                            int(chosen["active_at_arrival"]),
                            int(chosen["cap"]),
                        )
                    )
                    continue
            elif _best is not None and float(_best["queue_wait_h"]) < float(chosen["queue_wait_h"]) - 1e-9:
                chosen = _best   # feasible-but-slow: take a faster reachable station
        

        original_station_id = int(event["station_id"])
        original_station_row = station_rows.get(original_station_id)
        station_id = int(chosen["station_id"])
        final_station_row = station_rows.get(station_id)
        scheduler_reroute_fields = _empty_reroute_fields(original_station_row, final_station_row)
        if station_id != original_station_id:
            _cons = float((agent_consumption_by_id or {}).get(int(event.get("agent_id", -1)), charging_cfg.get("mean_consumption_kwh_per_km", 0.18)))
            if _cons <= 0.0:
                _cons = 0.18
            _soc_for_reroute = finite_or_default(event.get("soc_before_charge_percent"), float("nan"))
            _batt_for_reroute = finite_or_default(
                (agent_capacity_by_id or {}).get(int(event.get("agent_id", -1))),
                float("nan"),
            )
            scheduler_reroute_fields, scheduler_reroute_error = _physical_reroute_fields(
                agent_id=int(event.get("agent_id", -1)),
                day=int(event.get("day", 0)),
                original_station=original_station_row,
                final_station=final_station_row,
                charging_cfg=charging_cfg,
                distance_lookup=distance_lookup,
                travel_time_lookup=travel_time_lookup,
                current_soc_percent=_soc_for_reroute,
                battery_capacity_kwh=_batt_for_reroute,
                consumption_kwh_per_km=_cons,
            )
            if scheduler_reroute_error is not None:
                chosen = evaluate_candidate(original_station_id)
                station_id = original_station_id
                final_station_row = original_station_row
                scheduler_reroute_fields = _empty_reroute_fields(original_station_row, original_station_row)
            elif float(scheduler_reroute_fields.get("physical_reroute_h", 0.0)) > 0.0:
                station_arrival_h = float(base_station_arrival_h) + float(scheduler_reroute_fields["physical_reroute_h"])
                chosen = evaluate_candidate(station_id, request_time_h=station_arrival_h)
                if not bool(chosen["feasible"]):
                    record_soc_correction(
                        event,
                        delivered_energy_kwh=0.0,
                        delivered_soc_after_percent=event.get("soc_before_charge_percent"),
                    )
                    extra_deferred.append(
                        defer_from_event(
                            event,
                            str(chosen["reason"] or "no_time_after_queue"),
                            float(chosen["queue_wait_h"]),
                            float(chosen["service_start_h"]),
                            int(chosen["active_at_arrival"]),
                            int(chosen["cap"]),
                        )
                    )
                    continue
        if not chosen["feasible"]:
            record_soc_correction(event, 0.0, event.get("soc_before_charge_percent"))
            extra_deferred.append(defer_from_event(
                event, str(chosen["reason"] or "no_time_after_queue"),
                chosen["queue_wait_h"], chosen["service_start_h"],
                chosen["active_at_arrival"], chosen["cap"],
            ))
            continue
        cap = int(chosen["cap"])
        heap = station_next_free[station_id]
        if int(chosen["active_at_arrival"]) >= cap and heap:
            heapq.heappop(heap)
        service_start_h = float(chosen["service_start_h"])
        queue_wait_h = float(chosen["queue_wait_h"])
        actual_duration_h = float(chosen["actual_duration_h"])
        scale = float(chosen["scale"])
        energy_kwh = float(chosen["energy_kwh"])
        if station_id != int(event["station_id"]):
            alt_row = station_rows[station_id]
            event["station_id"] = int(station_id)
            event["node"] = int(alt_row.get("node", event.get("node", -1)))
            event["district_id"] = int(alt_row.get("district_id", event.get("district_id", -1)))
            if "tariff_eur_per_kwh" in alt_row:
                event["tariff_eur_per_kwh"] = float(alt_row["tariff_eur_per_kwh"])
            event["secondary_search_retry"] = int(event.get("secondary_search_retry", 0) or 0) + 1

        event.setdefault("original_station_id", scheduler_reroute_fields.get("original_station_id"))
        event.setdefault("original_node", scheduler_reroute_fields.get("original_node"))
        event.setdefault("original_station_district", scheduler_reroute_fields.get("original_station_district"))
        event["final_station_id"] = int(event.get("station_id", -1))
        event["final_node"] = int(event.get("node", -1))
        event["final_station_district"] = int(event.get("district_id", -1))
        event["scheduler_reroute_tier"] = int(scheduler_reroute_fields.get("reroute_tier", 0))
        event["scheduler_reroute_distance_km"] = float(scheduler_reroute_fields.get("reroute_distance_km", 0.0))
        event["scheduler_reroute_travel_time_h"] = float(scheduler_reroute_fields.get("reroute_travel_time_h", 0.0))
        event["scheduler_same_node_station_transfer_time_h"] = float(
            scheduler_reroute_fields.get("same_node_station_transfer_time_h", 0.0)
        )
        event["scheduler_physical_reroute_h"] = float(scheduler_reroute_fields.get("physical_reroute_h", 0.0))
        event["scheduler_reroute_soc_drain_percent"] = float(
            scheduler_reroute_fields.get("reroute_soc_drain_percent", 0.0)
        )
        event["scheduler_reroute_energy_kwh"] = float(scheduler_reroute_fields.get("reroute_energy_kwh", 0.0))
        event["reroute_tier"] = max(
            int(event.get("reroute_tier", 0) or 0),
            int(scheduler_reroute_fields.get("reroute_tier", 0) or 0),
        )
        event["reroute_distance_km"] = float(event.get("reroute_distance_km", 0.0) or 0.0) + float(
            scheduler_reroute_fields.get("reroute_distance_km", 0.0)
        )
        event["reroute_travel_time_h"] = float(event.get("reroute_travel_time_h", 0.0) or 0.0) + float(
            scheduler_reroute_fields.get("reroute_travel_time_h", 0.0)
        )
        event["same_node_station_transfer_time_h"] = float(
            event.get("same_node_station_transfer_time_h", 0.0) or 0.0
        ) + float(scheduler_reroute_fields.get("same_node_station_transfer_time_h", 0.0))
        event["physical_reroute_h"] = float(event.get("physical_reroute_h", 0.0) or 0.0) + float(
            scheduler_reroute_fields.get("physical_reroute_h", 0.0)
        )
        event["reroute_soc_drain_percent"] = float(event.get("reroute_soc_drain_percent", 0.0) or 0.0) + float(
            scheduler_reroute_fields.get("reroute_soc_drain_percent", 0.0)
        )
        event["reroute_energy_kwh"] = float(event.get("reroute_energy_kwh", 0.0) or 0.0) + float(
            scheduler_reroute_fields.get("reroute_energy_kwh", 0.0)
        )
        event["reroute_distance_imputed"] = bool(event.get("reroute_distance_imputed", False))
        event["station_arrival_time_h"] = float(base_station_arrival_h) + float(
            scheduler_reroute_fields.get("physical_reroute_h", 0.0)
        )

        if energy_kwh < min_public_energy_kwh - 1e-9:
            record_soc_correction(
                event,
                delivered_energy_kwh=0.0,
                delivered_soc_after_percent=event.get("soc_before_charge_percent"),
            )
            extra_deferred.append(
                defer_from_event(event, "no_time_after_queue", queue_wait_h, service_start_h, int(chosen["active_at_arrival"]), cap)
            )
            continue

        # 2026-05-18: session may end after midnight; the heap
        # carries the TRUE release time so a cross-midnight session keeps
        # the port occupied for the rest of the day (within-day arrivals
        # have request_h<24 < this entry, so it is never popped early —
        # physically correct, was artificially freed at midnight before).
        # Per-bin accumulators bound the post-24h tail (guarded).
        end_h = service_start_h + actual_duration_h
        heapq.heappush(heap, end_h)
        event["service_start_time_h"] = float(service_start_h)
        event["start_time_h"] = float(service_start_h)
        event["end_time_h"] = float(end_h)
        event["queue_wait_h"] = float(queue_wait_h)
        event["queue_wait_max_h"] = float(queue_wait_max_h)
        event["active_sessions_at_arrival"] = int(chosen["active_at_arrival"])
        event["occupied_ports_at_arrival"] = int(min(int(chosen["active_at_arrival"]), cap))
        event["queue_length_at_arrival"] = int(max(0, int(chosen["active_at_arrival"]) - cap))
        event["num_chargers_at_station"] = int(cap)
        event["available_charge_window_h"] = float(max(0.0, parking_deadline_h - service_start_h))
        scheduler_drain_pp = float(event.get("scheduler_reroute_soc_drain_percent", 0.0) or 0.0)
        if scale < 1.0 or scheduler_drain_pp > 1e-9:
            soc_before = float(event.get("soc_before_charge_percent", float("nan")))
            battery_kwh = finite_or_default(
                (agent_capacity_by_id or {}).get(int(event.get("agent_id", -1))),
                float("nan"),
            )
            soc_before_new = max(0.0, soc_before - scheduler_drain_pp) if math.isfinite(soc_before) else soc_before
            if math.isfinite(soc_before_new) and math.isfinite(battery_kwh) and battery_kwh > 0.0:
                soc_after_new = float(soc_before_new + 100.0 * energy_kwh / battery_kwh)
            else:
                soc_after_old = float(event.get("soc_after_charge_percent", soc_before))
                soc_after_new = float(soc_before_new + (soc_after_old - soc_before) * scale)
            record_soc_correction(
                event,
                delivered_energy_kwh=energy_kwh,
                delivered_soc_after_percent=soc_after_new,
            )
            record_physical_reroute_correction(event)
            event["soc_before_charge_percent"] = soc_before_new
            event["energy_kwh"] = float(energy_kwh)
            event["soc_after_charge_percent"] = soc_after_new
        elif float(event.get("scheduler_physical_reroute_h", 0.0) or 0.0) > 1e-9:
            record_physical_reroute_correction(event)
        adjusted_public.append(event)

    combined = non_public + adjusted_public
    combined.sort(
        key=lambda event: (
            int(event.get("day", 0)),
            float(event.get("start_time_h", event.get("requested_start_time_h", 0.0))),
            int(event.get("agent_id", 0)),
        )
    )
    return combined, deferred_events + extra_deferred, {
        int(agent_id): {
            "energy_kwh": float(values["energy_kwh"]),
            "soc_percent": float(values["soc_percent"]),
            "reroute_distance_km": float(values.get("reroute_distance_km", 0.0)),
            "reroute_energy_kwh": float(values.get("reroute_energy_kwh", 0.0)),
            "physical_reroute_h": float(values.get("physical_reroute_h", 0.0)),
        }
        for agent_id, values in soc_corrections.items()
        if (
            values["energy_kwh"] > 1e-9
            or values["soc_percent"] > 1e-9
            or values.get("reroute_distance_km", 0.0) > 1e-9
            or values.get("reroute_energy_kwh", 0.0) > 1e-9
            or values.get("physical_reroute_h", 0.0) > 1e-9
        )
    }

def _apply_public_scheduler_soc_corrections(
    agents,
    trace_rows: list[dict],
    day: int,
    corrections: dict[int, dict[str, float]],
) -> None:
    """Apply post-scheduler charge reductions to live agent state and traces."""
    if not corrections:
        return

    agents_by_id = {int(agent.agent_id): agent for agent in agents}
    current_day_traces: dict[int, dict] = {}
    for row in trace_rows:
        try:
            row_day = int(row.get("day", -1))
            agent_id = int(row.get("agent_id"))
        except (TypeError, ValueError):
            continue
        if row_day == int(day):
            current_day_traces[agent_id] = row

    for agent_id, values in corrections.items():
        removed_energy_kwh = max(0.0, float(values.get("energy_kwh", 0.0)))
        removed_soc_percent = max(0.0, float(values.get("soc_percent", 0.0)))
        reroute_distance_km = max(0.0, float(values.get("reroute_distance_km", 0.0)))
        reroute_energy_kwh = max(0.0, float(values.get("reroute_energy_kwh", 0.0)))
        physical_reroute_h = max(0.0, float(values.get("physical_reroute_h", 0.0)))
        if (
            removed_energy_kwh <= 1e-9
            and removed_soc_percent <= 1e-9
            and reroute_distance_km <= 1e-9
            and reroute_energy_kwh <= 1e-9
            and physical_reroute_h <= 1e-9
        ):
            continue

        agent = agents_by_id.get(int(agent_id))
        if agent is not None and removed_soc_percent > 0.0:
            agent.current_soc_percent = max(
                0.0,
                min(100.0, float(agent.current_soc_percent) - removed_soc_percent),
            )

        trace = current_day_traces.get(int(agent_id))
        if trace is None:
            continue
        if reroute_distance_km > 0.0 or reroute_energy_kwh > 0.0 or physical_reroute_h > 0.0:
            trace["distance_km"] = float(trace.get("distance_km", 0.0)) + reroute_distance_km
            trace["driving_energy_kwh"] = (
                float(trace.get("driving_energy_kwh", 0.0)) + reroute_energy_kwh
            )
            trace["physical_reroute_distance_km"] = (
                float(trace.get("physical_reroute_distance_km", 0.0)) + reroute_distance_km
            )
            trace["physical_reroute_energy_kwh"] = (
                float(trace.get("physical_reroute_energy_kwh", 0.0)) + reroute_energy_kwh
            )
            trace["physical_reroute_h"] = (
                float(trace.get("physical_reroute_h", 0.0)) + physical_reroute_h
            )
            trace["physical_reroute_events"] = int(trace.get("physical_reroute_events", 0)) + 1
        trace["charged_energy_kwh"] = max(
            0.0,
            float(trace.get("charged_energy_kwh", 0.0)) - removed_energy_kwh,
        )
        if removed_soc_percent > 0.0:
            adjusted_end_soc = max(
                0.0,
                min(100.0, float(trace.get("end_soc_percent", 0.0)) - removed_soc_percent),
            )
            trace["end_soc_percent"] = adjusted_end_soc
            trace["min_soc_percent_during_day"] = min(
                float(trace.get("min_soc_percent_during_day", adjusted_end_soc)),
                adjusted_end_soc,
            )
        trace["public_scheduler_soc_correction_kwh"] = (
            float(trace.get("public_scheduler_soc_correction_kwh", 0.0))
            + removed_energy_kwh
        )
        trace["public_scheduler_soc_correction_pp"] = (
            float(trace.get("public_scheduler_soc_correction_pp", 0.0))
            + removed_soc_percent
        )

def _iter_bin_overlap_fractions(
    start_time_h: float,
    end_time_h: float,
    time_step_minutes: int,
):
    """Generator wrapper preserving the historical API. Inner numerical
    kernel is JIT-compiled via numba (when available)."""
    bins_arr, fracs_arr = _iter_bin_overlap_arrays(
        float(start_time_h),
        float(end_time_h),
        int(time_step_minutes),
    )
    for k in range(bins_arr.shape[0]):
        yield int(bins_arr[k]), float(fracs_arr[k])

def _build_station_history_frame(
    day: int,
    day_type: str,
    charging_events: list[dict],
    deferred_events: list[dict],
    station_inventory: pd.DataFrame,
    time_bins_per_day: int,
    time_step_minutes: int,
    population_weight: float,
) -> pd.DataFrame:
    rows = []
    public_events = [event for event in charging_events if event["location_kind"] == "public" and event["station_id"] is not None]
    queue_failed_events = [
        event
        for event in deferred_events
        if event.get("station_id") is not None
        and str(event.get("reason", "")) in {"queue_timeout", "no_time_after_queue"}
    ]
    grouped_events = defaultdict(list)
    for event in public_events:
        grouped_events[int(event["station_id"])].append(event)
    grouped_failed_events = defaultdict(list)
    for event in queue_failed_events:
        grouped_failed_events[int(event["station_id"])].append(event)

    def _requested_time_h(event: dict) -> float:
        return float(event.get("requested_start_time_h", event.get("time_h", event.get("start_time_h", 0.0))))

    for _, station in station_inventory.iterrows():
        station_id = int(station["station_id"])
        events = grouped_events.get(station_id, [])
        attempts = events + grouped_failed_events.get(station_id, [])
        if events:
            overall_mean_duration = np.mean(
                [max(1e-6, float(event["end_time_h"]) - float(event["start_time_h"])) for event in events]
            )
            default_service_rate = 1.0 / overall_mean_duration
        else:
            default_service_rate = 1.0
        for time_bin in range(time_bins_per_day):
            bin_start_h = time_bin * time_step_minutes / 60.0
            bin_end_h = bin_start_h + time_step_minutes / 60.0
            arrivals = [
                event
                for event in attempts
                if bin_start_h <= _requested_time_h(event) < bin_end_h
            ]
            successful_arrivals = [
                event
                for event in events
                if bin_start_h <= _requested_time_h(event) < bin_end_h
            ]
            occupied_ports = float(population_weight) * sum(
                max(
                    0.0,
                    min(float(event["end_time_h"]), float(bin_end_h))
                    - max(float(event["start_time_h"]), float(bin_start_h)),
                )
                / max(1e-9, float(time_step_minutes) / 60.0)
                for event in events
                if float(event["start_time_h"]) < bin_end_h and float(event["end_time_h"]) > bin_start_h
            )
            if successful_arrivals:
                mean_duration_h = np.mean(
                    [max(1e-6, float(event["end_time_h"]) - float(event["start_time_h"])) for event in successful_arrivals]
                )
                service_rate_per_h = 1.0 / mean_duration_h
            else:
                service_rate_per_h = default_service_rate
            arrival_rate_per_h = float(population_weight) * len(arrivals) / (time_step_minutes / 60.0)
            metric_row = calculate_station_waiting_metrics(
                station_id=station_id,
                district_id=int(station["district_id"]),
                num_chargers=int(station["num_chargers"]),
                arrival_rate_per_h=float(arrival_rate_per_h),
                service_rate_per_h=float(service_rate_per_h),
                occupied_ports=float(occupied_ports),
            )
            metric_row.update(
                {
                    "day": int(day),
                    "day_type": str(day_type),
                    "time_bin": int(time_bin),
                    "hour_of_day": float(bin_start_h),
                }
            )
            rows.append(metric_row)
    return pd.DataFrame(rows).sort_values(["station_id", "time_bin"]).reset_index(drop=True)

def _build_event_queue_metrics_frame(
    day: int,
    day_type: str,
    charging_events: list[dict],
    deferred_events: list[dict],
    district_ids: list[int],
    time_bins_per_day: int,
    time_step_minutes: int,
    population_weight: float,
    stranded_events: list[dict] | None = None,
) -> pd.DataFrame:
    """Event-observed queue reliability per district/time bin.

    The Erlang metrics in station history are model-based. These columns are
    measured directly from accepted and deferred public charging attempts so
    zero-wait results can be audited against the actual event stream.

    The `_all_evt` variants extend R_Conn to a system-level definition that
    counts EVERY intended charging attempt (home, work, public) and treats
    any failed intent as a connection failure: home_power_outage,
    work_power_outage, queue_timeout, no_time_after_queue,
    reroute_lookup_missing, reroute_drained_unreachable,
    missed_parking_window, no_station_available, battery_critical_in_trip,
    battery_depleted, battery_critical_idle.
    """
    rows: list[dict] = []
    keyed: dict[tuple[int, int], dict] = {}
    for district_id in district_ids:
        for time_bin in range(time_bins_per_day):
            keyed[(int(district_id), int(time_bin))] = {
                "day": int(day),
                "day_type": str(day_type),
                "district_id": int(district_id),
                "time_bin": int(time_bin),
                "charging_attempts_evt": 0.0,
                "charging_served_evt": 0.0,
                "queue_failures_evt": 0.0,
                "queue_wait_gt0_events_evt": 0.0,
                "queue_wait_gt5min_events_evt": 0.0,
                "queue_wait_gt15min_events_evt": 0.0,
                "queue_timeout_events_evt": 0.0,
                "no_time_after_queue_events_evt": 0.0,
                "queue_wait_mean_h_evt": 0.0,
                "queue_wait_p95_h_evt": 0.0,
                "queue_wait_max_h_evt": 0.0,
                "r_conn_evt": 1.0,
                "r_conn_evt_5min": 1.0,
                "r_conn_evt_15min": 1.0,
                "_wait_values": [],
                # 2026-05-14: system-level (all-location) R_Conn columns.
                "charging_attempts_all_evt": 0.0,
                "charging_served_all_evt": 0.0,
                "intent_failures_all_evt": 0.0,
                "home_outage_failures_evt": 0.0,
                "work_outage_failures_evt": 0.0,
                "battery_critical_failures_evt": 0.0,
                "no_station_failures_evt": 0.0,
                "missed_window_failures_evt": 0.0,
                "r_conn_all_evt": 1.0,
            }

    def _bin_from_event(event: dict) -> int:
        event_time = None
        for key in ("requested_start_time_h", "time_h", "start_time_h", "arrival_time_h", "hour_in_day"):
            if key not in event:
                continue
            try:
                candidate = float(event.get(key))
            except (TypeError, ValueError):
                continue
            if math.isfinite(candidate):
                event_time = candidate
                break
        if event_time is None:
            event_time = 0.0
        return hour_to_time_bin(float(event_time), time_step_minutes=time_step_minutes)

    def _observed_deferred_wait_h(event: dict) -> float:
        """Realized wait for failed queue attempts.

        For deferred queue failures, `queue_wait_h` is the projected time until
        a port becomes free. If it exceeds the driver's SoC-based tolerance, the
        driver gives up at `queue_wait_max_h`, not at the projected port-free
        time. Keep the uncapped projected value in deferred_events.csv, but use
        the realized cap for WT summary columns.
        """
        try:
            projected_wait_h = float(event.get("queue_wait_h", 0.0))
        except (TypeError, ValueError):
            projected_wait_h = 0.0
        if not math.isfinite(projected_wait_h):
            projected_wait_h = 0.0
        projected_wait_h = max(0.0, projected_wait_h)

        try:
            max_wait_h = float(event.get("queue_wait_max_h"))
        except (TypeError, ValueError):
            max_wait_h = 0.25
        if math.isfinite(max_wait_h) and max_wait_h >= 0.0:
            return min(projected_wait_h, max_wait_h)
        return min(projected_wait_h, 0.25)

    for event in charging_events:
        district_id = int(event.get("district_id", -1))
        time_bin = _bin_from_event(event)
        row = keyed.get((district_id, time_bin))
        if row is None:
            continue
        loc_kind = str(event.get("location_kind", ""))
        # system-level (all-location) counter
        row["charging_attempts_all_evt"] += float(population_weight)
        row["charging_served_all_evt"] += float(population_weight)
        # public-only counters (unchanged behaviour)
        if loc_kind != "public" or event.get("station_id") is None:
            continue
        wait_h = max(0.0, float(event.get("queue_wait_h", 0.0)))
        row["charging_attempts_evt"] += float(population_weight)
        row["charging_served_evt"] += float(population_weight)
        row["_wait_values"].append(wait_h)
        if wait_h > 1e-9:
            row["queue_wait_gt0_events_evt"] += float(population_weight)
        if wait_h > 5.0 / 60.0:
            row["queue_wait_gt5min_events_evt"] += float(population_weight)
        if wait_h > 15.0 / 60.0:
            row["queue_wait_gt15min_events_evt"] += float(population_weight)

    # ===== FIX B (2026-05-18) — F1 + C2 =====================
    # F1: the engine emits the deferral reason "relay_tripped_dead_charger"
    # (agent_day.py:819) but this set only had "relay_dead_charger" — a
    # string never produced — so relay-trip failures were counted in NO
    # reliability metric. C2: a dead/shed/relay charger IS a connection
    # failure; include those reasons in the public r_conn denominator too
    # so R_conn reflects relay/shed-caused inability to charge (sudden,
    # no awareness — exactly the protection-aware mechanism the papers
    # study). Verified in data: 4609 relay_tripped_dead_charger deferrals
    # in one gridON run, all previously invisible to R_conn.
    failed_reasons = {
        "queue_timeout", "no_time_after_queue",
        "relay_tripped_dead_charger", "shed_dead_charger", "phase_a_dead_charger",
        "reroute_lookup_missing", "reroute_drained_unreachable",
    }
    all_failed_deferred_reasons = {
        "queue_timeout",
        "no_time_after_queue",
        "missed_parking_window",
        "phase_a_dead_charger",
        "shed_dead_charger",
        "relay_tripped_dead_charger",
        "reroute_lookup_missing",
        "reroute_drained_unreachable",
    }
    
    for event in deferred_events:
        reason = str(event.get("reason", ""))
        district_id = int(event.get("district_id", -1))
        time_bin = _bin_from_event(event)
        row = keyed.get((district_id, time_bin))
        if row is None:
            continue
        # system-level: any deferred failure reason counts as one intent failure
        if reason in all_failed_deferred_reasons:
            row["charging_attempts_all_evt"] += float(population_weight)
            row["intent_failures_all_evt"] += float(population_weight)
            if reason == "missed_parking_window":
                row["missed_window_failures_evt"] += float(population_weight)
        if reason not in failed_reasons:
            continue
        row["charging_attempts_evt"] += float(population_weight)
        row["queue_failures_evt"] += float(population_weight)
        if reason in {"queue_timeout", "no_time_after_queue"}:
            row["_wait_values"].append(_observed_deferred_wait_h(event))
        if reason == "queue_timeout":
            row["queue_timeout_events_evt"] += float(population_weight)
        else:
            row["no_time_after_queue_events_evt"] += float(population_weight)

    # 2026-05-14: stranded events (home/work outage + battery exhaustion +
    # no_station_available) count as failed intended attempts for the
    # system-level R_Conn_all metric. They are NOT included in the
    # public-only r_conn_evt because they did not reach a public station.
    if stranded_events:
        home_work_outage_reasons = {"home_power_outage", "work_power_outage"}
        battery_reasons = {
            "battery_critical_in_trip",
            "battery_depleted",
            "battery_depleted_idle",
            "battery_critical_idle",
        }
        no_station_reasons = {"no_station_available"}
        all_strand_failure_reasons = (
            home_work_outage_reasons | battery_reasons | no_station_reasons
        )
        for event in stranded_events:
            reason = str(event.get("reason", ""))
            if reason not in all_strand_failure_reasons:
                continue
            district_id = int(event.get("district_id", -1))
            time_bin = _bin_from_event(event)
            row = keyed.get((district_id, time_bin))
            if row is None:
                continue
            row["charging_attempts_all_evt"] += float(population_weight)
            row["intent_failures_all_evt"] += float(population_weight)
            if reason == "home_power_outage":
                row["home_outage_failures_evt"] += float(population_weight)
            elif reason == "work_power_outage":
                row["work_outage_failures_evt"] += float(population_weight)
            elif reason in battery_reasons:
                row["battery_critical_failures_evt"] += float(population_weight)
            elif reason in no_station_reasons:
                row["no_station_failures_evt"] += float(population_weight)

    for row in keyed.values():
        waits = row.pop("_wait_values")
        if waits:
            row["queue_wait_mean_h_evt"] = float(np.mean(waits))
            row["queue_wait_p95_h_evt"] = float(np.percentile(waits, 95))
            row["queue_wait_max_h_evt"] = float(np.max(waits))
        attempts = float(row["charging_attempts_evt"])
        if attempts > 0.0:
            row["r_conn_evt"] = max(0.0, 1.0 - float(row["queue_failures_evt"]) / attempts)
            row["r_conn_evt_5min"] = max(
                0.0,
                1.0
                - (
                    float(row["queue_wait_gt5min_events_evt"])
                    + float(row["queue_failures_evt"])
                )
                / attempts,
            )
            row["r_conn_evt_15min"] = max(
                0.0,
                1.0
                - (
                    float(row["queue_wait_gt15min_events_evt"])
                    + float(row["queue_failures_evt"])
                )
                / attempts,
            )
        attempts_all = float(row["charging_attempts_all_evt"])
        if attempts_all > 0.0:
            row["r_conn_all_evt"] = max(
                0.0,
                1.0 - float(row["intent_failures_all_evt"]) / attempts_all,
            )
        rows.append(row)
    return pd.DataFrame(rows).sort_values(["district_id", "time_bin"]).reset_index(drop=True)

def _run_power_flow_with_fallback(net) -> tuple[list[float], list[float], str]:
    import pandapower as pp

    attempts = [
        {"max_iteration": 10, "tolerance_mva": 1e-8},
        {"max_iteration": 50, "tolerance_mva": 1e-4},
        {"max_iteration": 50, "tolerance_mva": 1e-4, "init": "flat"},
    ]
    for kwargs in attempts:
        try:
            pp.runpp(net, **kwargs)
            return (
                [
                    float(v) if math.isfinite(float(v)) else 0.0
                    for v in net.res_bus["vm_pu"].tolist()
                ],
                [
                    float(v) if math.isfinite(float(v)) else 0.0
                    for v in net.res_line["loading_percent"].tolist()
                ],
                "ac",
            )
        except Exception:
            continue

    try:
        pp.rundcpp(net)
        line_loading = (
            net.res_line["loading_percent"].tolist()
            if hasattr(net, "res_line") and "loading_percent" in net.res_line
            else [float("nan")] * len(net.line)
        )
        return (
            [0.0] * len(net.bus),
            [float(v) if math.isfinite(float(v)) else 0.0 for v in line_loading],
            "dc_fallback",
        )
    except Exception:
        return (
            [0.0] * len(net.bus),
            [0.0] * len(net.line),
            "failed",
        )

def _run_daily_power_flow(
    day: int,
    day_type: str,
    config_data: dict,
    base_load_profile_df: pd.DataFrame,
    district_charge_load_mw: dict[int, list[float]],
    time_bins_per_day: int,
    time_step_minutes: int,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    power_cfg = deepcopy(config_data["power"])
    pf = float(power_cfg["power_factor"])
    reactive_multiplier = math.tan(math.acos(pf))
    case = PowerCase(config_data, base_load_profile_df)
    generation_capacity_mw = case.capacity_mw
    district_rows = []
    bus_rows = []
    line_rows = []
    # 2026-05-16 REALISTIC RELAY DEAD-CHARGER GATE.
    # Track which districts' buses are genuinely DISCONNECTED FROM GENERATION
    # after the relay trips (a topology-connectivity test on the post-trip
    # network), excluding the scheduled-outage district which is handled
    # separately. Topology is used rather than the solved voltage because the
    # AC power flow flaps to spurious 0 V at multiple buses during a scheduled
    # outage (non-convergence of the islanded sub-network); voltage is not a
    # trustworthy relay-collapse signal during outage bins. The old heuristic
    # ("any line into the bus tripped → whole district dead") spuriously
    # blacked out buses (e.g. the slack bus 1) that physically cannot lose
    # power from a single line trip.
    _relay_voltage_isolated: set[int] = set()
    # Per-bin relay-isolated district sets for this day. The published set is
    # consulted at PER-BIN resolution by the next day's agent loop, so a
    # relay trip that resets within 8 h does not contaminate a whole
    # subsequent day (the day-granular union was over-counting badly).
    _relay_isolated_by_bin: dict[int, set[int]] = {}
    try:
        import pandapower.topology as _pp_topology  # noqa: WPS433
    except Exception:
        _pp_topology = None

    if case.dispatch_basis != "total_load":  # dev40-G2 is implemented in the chronological grid only
        raise NotImplementedError("power.dispatch_basis='connected_load' requires simulation.execution_mode='chronological'")
    for time_bin in range(time_bins_per_day):
        scenario_net = case.make_net()
        base_net = case.make_net()
        base_loads = case.base_loads(time_bin)
        system_base_load_mw = float(sum(base_loads.values()))
        system_ev_load_mw = float(sum(float(district_charge_load_mw[d][time_bin]) for d in case.districts))
        system_total_load_mw = system_base_load_mw + system_ev_load_mw
        case.set_loads(base_net, base_loads, {d: 0.0 for d in case.districts}, reactive_multiplier)
        case.set_loads(scenario_net, base_loads, {d: float(district_charge_load_mw[d][time_bin]) for d in case.districts}, reactive_multiplier)
        case.dispatch(base_net, system_base_load_mw)
        case.dispatch(scenario_net, system_total_load_mw)

        outage_districts = outage_districts_at(
            day=day,
            hour_in_day=time_bin * time_step_minutes / 60.0,
            outage_config=config_data["outage"],
        )
        # merge any currently-shedding districts into the effective outage
        # set for this bin. LoadSheddingState is stashed by run_simulation().
        _shed_state = config_data.get("_shed_state")
        _shed_set = set()
        if _shed_state is not None and hasattr(_shed_state, "enabled") and _shed_state.enabled:
            # On FIRST solve of the bin we haven't computed slack utilization yet,
            # so shed.update needs the POST-solve net. Do a 2-pass: first solve
            # without shed; update shed state; if it added a district, re-solve.
            # Simpler and cheaper: just use the shed-set from the PREVIOUS bin by
            # reading shed_state._active_shed_district (if any).
            if getattr(_shed_state, "_active_shed_district", None) is not None:
                _shed_set = {int(_shed_state._active_shed_district)}
        effective_outage = set(outage_districts) | _shed_set
        for district_id in sorted(effective_outage):
            case.apply_outage(scenario_net, int(district_id))
            case.apply_outage(base_net, int(district_id))

        # before solving, disable any lines tripped on previous bins.
        _relay_state = config_data.get("_relay_state")
        if _relay_state is not None and hasattr(_relay_state, "tripped_line_ids"):
            for lid in _relay_state.tripped_line_ids:
                if lid in scenario_net.line.index:
                    scenario_net.line.loc[lid, "in_service"] = False

        base_vm, _base_line_loading, base_solver_mode = _run_power_flow_with_fallback(base_net)
        scenario_vm, line_loading, scenario_solver_mode = _run_power_flow_with_fallback(scenario_net)

        # relay check + shed trigger (both post-solve)
        if _relay_state is not None and hasattr(_relay_state, "update_and_trip"):
            try:
                _relay_state.update_and_trip(scenario_net, day=day, hour_in_day=time_bin * time_step_minutes / 60.0)
            except Exception:
                pass
        if _shed_state is not None and hasattr(_shed_state, "update"):
            try:
                _shed_state.update(scenario_net, day=day, hour_in_day=time_bin * time_step_minutes / 60.0)
            except Exception:
                pass
        _outaged_now = outage_districts_at(
            day=day,
            hour_in_day=time_bin * time_step_minutes / 60.0,
            outage_config=config_data["outage"],
        )
        outage_active = bool(_outaged_now)

        # Record relay-caused bus isolation by the relay's MARGINAL effect: a
        # district is relay-dead iff it is not serviceable WITH the tripped
        # lines out of service but WOULD be serviceable if those same lines were
        # back in service, holding the scheduled outage constant.
        _rs_now = config_data.get("_relay_state")
        _tripped_now = (
            set(int(x) for x in _rs_now.tripped_line_ids)
            if (_rs_now is not None and getattr(_rs_now, "tripped_line_ids", None))
            else set()
        )
        _protection_aware_cfg = config_data.get("protection_aware") or {}
        if _tripped_now and bool(_protection_aware_cfg.get("enabled", False)):
            try:
                _eval = evaluate_relay_serviceability(
                    scenario_net,
                    power_cfg,
                    day=int(day),
                    time_bin=int(time_bin),
                    hour_of_day=float(time_bin * time_step_minutes / 60.0),
                    tripped_line_ids=set(_tripped_now),
                    scheduled_outage_districts=set(int(x) for x in _outaged_now),
                    run_power_flow=_run_power_flow_with_fallback,
                    options=_protection_aware_cfg,
                )
                if bool(_protection_aware_cfg.get("export_trace", True)):
                    config_data.setdefault("_protection_aware_trace_rows", []).extend(_eval.trace_rows)
                _bin_set = set(int(x) for x in _eval.relay_dead_districts)
                if _bin_set:
                    _relay_voltage_isolated.update(_bin_set)
                    _relay_isolated_by_bin[int(time_bin)] = _bin_set
            except Exception as _exc:
                LOGGER.warning("protection-aware relay serviceability failed: %s", _exc)
        elif _tripped_now and _pp_topology is not None:
            try:
                # A bus is "supplied" if it can reach ANY generation, not only
                # the ext_grid slack. District 2 (bus index 1) hosts 8 local
                # generators (~150 MW); islanding it from the slack does NOT
                # de-energise it. Treat every ext_grid bus AND every gen bus
                # as a supply point.
                _supply_buses = set(int(b) for b in scenario_net.ext_grid.bus.tolist())
                if len(scenario_net.gen):
                    _supply_buses |= set(int(b) for b in scenario_net.gen.bus.tolist())
                _unsup_with = set(
                    int(b) for b in _pp_topology.unsupplied_buses(scenario_net, slacks=_supply_buses)
                )
                # Counterfactual: re-energise the relay-tripped lines only.
                _saved = {}
                for _li in _tripped_now:
                    if _li in scenario_net.line.index:
                        _saved[_li] = bool(scenario_net.line.loc[_li, "in_service"])
                        scenario_net.line.loc[_li, "in_service"] = True
                _unsup_without = set(
                    int(b) for b in _pp_topology.unsupplied_buses(scenario_net, slacks=_supply_buses)
                )
                # restore
                for _li, _v in _saved.items():
                    scenario_net.line.loc[_li, "in_service"] = _v
                _relay_marginal = _unsup_with - _unsup_without
                _bin_set: set[int] = set()
                for _b in _relay_marginal:
                    _d = case.bus_to_district.get(int(_b), -1)
                    if _d in _outaged_now:
                        continue
                    if _d in case.districts:
                        _relay_voltage_isolated.add(_d)
                        _bin_set.add(_d)
                if _bin_set:
                    _relay_isolated_by_bin[int(time_bin)] = _bin_set
            except Exception:
                pass

        undervoltage_threshold_pu = float(power_cfg.get("undervoltage_threshold_pu", 0.90))
        bus_to_district = {bus + 1: district for bus, district in case.bus_to_district.items()}
        nvd_by_district: dict[int, list[dict[str, float]]] = defaultdict(list)
        for bus_idx, scenario_raw in enumerate(scenario_vm, start=1):
            district_for_bus = bus_to_district.get(int(bus_idx))
            if district_for_bus is None:
                continue
            scenario_vm_eff = (
                float(scenario_raw)
                if math.isfinite(float(scenario_raw))
                else 0.0
            )
            base_raw = float(base_vm[bus_idx - 1])
            base_vm_eff = (
                base_raw
                if math.isfinite(base_raw) and abs(base_raw) > 1e-9
                else 1.0
            )
            nvd_by_district[int(district_for_bus)].append(
                calculate_nvd_both(
                    scenario_vm_eff,
                    base_vm_eff,
                    undervoltage_threshold_pu=undervoltage_threshold_pu,
                )
            )
        for district_id in case.districts:
            district_nvd = nvd_by_district.get(int(district_id), [])
            if district_nvd:
                nvd = {
                    "nvd_abs": max(float(item["nvd_abs"]) for item in district_nvd),
                    "nvd_delta": max(float(item["nvd_delta"]) for item in district_nvd),
                    "nvd_below_floor": max(float(item["nvd_below_floor"]) for item in district_nvd),
                    "nvd_paper": max(float(item["nvd_paper"]) for item in district_nvd),
                }
            else:
                nvd = calculate_nvd_both(
                    float(scenario_vm[case.district_buses[district_id][0]]),
                    float(base_vm[case.district_buses[district_id][0]]),
                    undervoltage_threshold_pu=undervoltage_threshold_pu,
                )
            district_bus_indices = {
                int(bus_id) - 1
                for bus_id, bus_district in bus_to_district.items()
                if int(bus_district) == int(district_id)
            }
            district_line_loading = [float(line_loading[idx]) / 100.0 for idx in case.district_lines[district_id]]

            district_rows.append(
                {
                    "day": int(day),
                    "day_type": str(day_type),
                    "district_id": int(district_id),
                    "time_bin": int(time_bin),
                    "hour_of_day": float(time_bin * time_step_minutes / 60.0),
                    "base_load_mw": float(base_loads[district_id]),
                    "ev_load_mw": float(district_charge_load_mw[district_id][time_bin]),
                    "total_load_mw": float(base_loads[district_id] + district_charge_load_mw[district_id][time_bin]),
                    "system_base_load_mw": float(system_base_load_mw),
                    "system_ev_load_mw": float(system_ev_load_mw),
                    "system_total_load_mw": float(system_total_load_mw),
                    "generation_capacity_mw": float(generation_capacity_mw),
                    "generation_headroom_mw": float(generation_capacity_mw - system_total_load_mw),
                    "over_generation_limit": bool(system_total_load_mw > generation_capacity_mw + 1e-9),
                    "outage_active": bool(outage_active),
                    "nvd_abs": float(nvd["nvd_abs"]),
                    "nvd_delta": float(nvd["nvd_delta"]),
                    "nvd_below_floor": float(nvd.get("nvd_below_floor", float("nan"))),
                    "nvd_paper": float(nvd.get("nvd_paper", float("nan"))),
                    "tlr": float(max(district_line_loading) if district_line_loading else 0.0),
                    "power_flow_mode": str(scenario_solver_mode),
                    "base_power_flow_mode": str(base_solver_mode),
                }
            )
        for bus_idx, vm_pu in enumerate(scenario_vm, start=1):
            vm_export = float(vm_pu) if math.isfinite(float(vm_pu)) else 0.0
            base_vm_raw = float(base_vm[bus_idx - 1])
            base_vm_export = (
                base_vm_raw
                if math.isfinite(base_vm_raw) and abs(base_vm_raw) > 1e-9
                else 1.0
            )
            bus_rows.append(
                {
                    "day": int(day),
                    "time_bin": int(time_bin),
                    "bus_id": int(bus_idx),
                    "vm_pu": float(vm_export),
                    "base_vm_pu": float(base_vm_export),
                    "power_flow_mode": str(scenario_solver_mode),
                    "base_power_flow_mode": str(base_solver_mode),
                }
            )
        for line_idx, loading_percent in enumerate(line_loading):
            loading_export = (
                float(loading_percent)
                if math.isfinite(float(loading_percent))
                else 0.0
            )
            line_rows.append(
                {
                    "day": int(day),
                    "time_bin": int(time_bin),
                    "line_id": str(scenario_net.line.loc[line_idx, "name"]),
                    "loading_percent": float(loading_export),
                    "tlr": float(loading_export) / 100.0,
                    "power_flow_mode": str(scenario_solver_mode),
                }
            )
    # Publish the relay-caused voltage-collapsed district set for the next
    # day's agent loop to consult (faithful replacement of the old
    # tripped-line→to-bus heuristic — see agent_day.py dead-charger gate).
    config_data["_relay_voltage_isolated_districts"] = set(_relay_voltage_isolated)
    config_data["_relay_isolated_by_bin"] = dict(_relay_isolated_by_bin)

    return pd.DataFrame(district_rows), pd.DataFrame(bus_rows), pd.DataFrame(line_rows)

def _build_system_summary_frame(
    day: int,
    day_type: str,
    state_frame: pd.DataFrame,
    district_charge_load_mw: dict[int, list[float]],
    base_load_profile_df: pd.DataFrame,
    line_loading_day: pd.DataFrame,
    district_qos_day: pd.DataFrame,
    time_bins_per_day: int,
    time_step_minutes: int,
    represented_population: float,
    generation_capacity_mw: float,
) -> pd.DataFrame:
    rows = []
    state_grouped = state_frame.groupby("time_bin", sort=True)
    qos_by_time = {
        int(time_bin): group
        for time_bin, group in district_qos_day.groupby("time_bin", sort=True)
    }
    line_by_time = {
        int(time_bin): group
        for time_bin, group in line_loading_day.groupby("time_bin", sort=True)
    }
    for time_bin in range(time_bins_per_day):
        state_group = state_grouped.get_group(time_bin) if time_bin in state_grouped.groups else pd.DataFrame()
        qos_group = qos_by_time.get(time_bin, pd.DataFrame())
        line_group = line_by_time.get(time_bin, pd.DataFrame())
        base_total_mw = _base_profile_total_for_bin(base_load_profile_df, time_bin)
        ev_total_mw = float(sum(float(district_charge_load_mw[district_id][time_bin]) for district_id in sorted(district_charge_load_mw)))
        tracked_population = float(
            state_group["eevd"].sum() + state_group["eevp"].sum() + state_group["eevc"].sum()
        ) if not state_group.empty else 0.0
        rows.append(
            {
                "day": int(day),
                "day_type": str(day_type),
                "time_bin": int(time_bin),
                "hour_of_day": float(time_bin * time_step_minutes / 60.0),
                "system_eevd": float(state_group["eevd"].sum()) if not state_group.empty else 0.0,
                "system_eevp": float(state_group["eevp"].sum()) if not state_group.empty else 0.0,
                "system_eevc": float(state_group["eevc"].sum()) if not state_group.empty else 0.0,
                "system_stranded": float(state_group["stranded"].sum()) if not state_group.empty else 0.0,
                "tracked_population": float(tracked_population),
                "represented_population": float(represented_population),
                "state_tracking_gap": float(represented_population - tracked_population),
                "state_tracking_gap_abs": float(abs(represented_population - tracked_population)),
                "system_base_load_mw": float(base_total_mw),
                "system_ev_load_mw": float(ev_total_mw),
                "system_total_load_mw": float(base_total_mw + ev_total_mw),
                "generation_capacity_mw": float(generation_capacity_mw),
                "generation_headroom_mw": float(generation_capacity_mw - (base_total_mw + ev_total_mw)),
                "over_generation_limit": bool(base_total_mw + ev_total_mw > generation_capacity_mw + 1e-9),
                "peak_line_tlr": float(line_group["tlr"].max()) if not line_group.empty else float("nan"),
                "max_nvd_delta": float(qos_group["nvd_delta"].max()) if not qos_group.empty else float("nan"),
                "power_flow_mode": str(qos_group["power_flow_mode"].mode().iloc[0]) if not qos_group.empty else "",
            }
        )
    return pd.DataFrame(rows)

def _write_agent_timestep_state_partition(
    results_root: Path,
    day: int,
    rows: list[dict],
    compression: str,
) -> dict:
    partitions_dir = results_root / "agent_timestep_states"
    partitions_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".csv.gz" if compression in ("gzip", "gzip_deterministic") else ".csv"  # dev39-F6 adds gzip_deterministic
    output_path = partitions_dir / f"day_{int(day):03d}{suffix}"
    from evcn.observability.state_export import OrderedStateRows, write_ordered_state_rows
    if isinstance(rows, OrderedStateRows):
        count = write_ordered_state_rows(rows, output_path, compression)
        return {"day": int(day), "path": str(output_path), "rows": count,
                "sha256": sha256_file(output_path)}
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values(["time_bin", "agent_id"]).reset_index(drop=True)
    if compression == "gzip":
        frame.to_csv(output_path, index=False, float_format="%.6f", lineterminator="\n", compression="gzip")
    elif compression == "gzip_deterministic":  # fixed gzip header time, reproducible file hashes
        frame.to_csv(output_path, index=False, float_format="%.6f", lineterminator="\n", compression={"method": "gzip", "mtime": 0})
    else:
        frame.to_csv(output_path, index=False, float_format="%.6f", lineterminator="\n")
    return {
        "day": int(day),
        "path": str(output_path),
        "rows": int(len(frame)),
        "sha256": sha256_file(output_path),
    }

def _summarize_daily_metrics(
    merged_day: pd.DataFrame,
    charging_events: list[dict],
    scenario_id: str,
    config_data: dict,
    population_weight: float,
) -> list[dict]:
    charging_df = pd.DataFrame(charging_events)
    rows = []
    for district_id, group in merged_day.groupby("district_id", sort=True):
        if charging_df.empty:
            aggregate_energy = 0.0
        else:
            aggregate_energy = float(
                charging_df.loc[charging_df["district_id"] == int(district_id), "energy_kwh"].sum()
            )
        aggregate_energy *= float(population_weight)
        rows.append(
            {
                "scenario_id": str(scenario_id),
                "location_key": str(config_data.get("location_key", "baseline")),
                "outage_duration_h": float(config_data["outage"].get("outage_duration_h", 0.0)),
                "district_id": int(district_id),
                "day": int(group["day"].iloc[0]),
                "day_type": str(group["day_type"].iloc[0]),
                "peak_uf": float(group["uf"].fillna(0.0).max()),
                "peak_nvd_delta": float(group["nvd_delta"].fillna(0.0).max()),
                "min_r_conn": float(group["r_conn"].fillna(1.0).min()),
                "min_r_conn_censored": (float(group["r_conn_censored"].min()) if "r_conn_censored" in group and group["r_conn_censored"].notna().any() else float("nan")),  
                "zero_attempt_bins": (int((group["charging_attempts_evt"].fillna(0.0) <= 0.0).sum()) if "charging_attempts_evt" in group else -1),  
                "min_r_conn_all_attempts_censored": (float(group["r_conn_all_attempts_censored"].min()) if "r_conn_all_attempts_censored" in group and group["r_conn_all_attempts_censored"].notna().any() else float("nan")),  
                "peak_tlr_incl_transformers": (float(group["tlr_incl_transformers"].max()) if "tlr_incl_transformers" in group and group["tlr_incl_transformers"].notna().any() else float("nan")),  
                "peak_nvd_delta_censored": (float(group["nvd_delta_censored"].max()) if "nvd_delta_censored" in group and group["nvd_delta_censored"].notna().any() else float("nan")),  
                "peak_tlr": float(group["tlr"].fillna(0.0).max()),
                "peak_eevd": float(group["eevd"].fillna(0.0).max()),
                "peak_eevp": float(group["eevp"].fillna(0.0).max()),
                "peak_eevc": float(group["eevc"].fillna(0.0).max()),
                "peak_ev_load_mw": float(group["ev_load_mw"].fillna(0.0).max()) if "ev_load_mw" in group else 0.0,
                "peak_total_load_mw": float(group["total_load_mw"].fillna(0.0).max()) if "total_load_mw" in group else 0.0,
                "peak_system_ev_load_mw": float(group["system_ev_load_mw"].fillna(0.0).max()) if "system_ev_load_mw" in group else 0.0,
                "peak_system_total_load_mw": float(group["system_total_load_mw"].fillna(0.0).max()) if "system_total_load_mw" in group else 0.0,
                "min_generation_headroom_mw": float(group["generation_headroom_mw"].min()) if "generation_headroom_mw" in group else float("nan"),
                "generation_limit_violations": int(group["over_generation_limit"].fillna(False).astype(bool).sum()) if "over_generation_limit" in group else 0,
                "state_tracking_gap_max": float(group["state_tracking_gap_abs"].fillna(0.0).max()) if "state_tracking_gap_abs" in group else 0.0,
                "power_flow_fallback_bins": int(
                    (~group["power_flow_mode"].fillna("ac").eq("ac")).sum()
                ) if "power_flow_mode" in group else 0,
                "aggregate_charging_energy_kwh": float(aggregate_energy),
            }
        )
    return rows

def _write_outputs(
    results_root: Path,
    config_data: dict,
    traces_df: pd.DataFrame,
    station_history_df: pd.DataFrame,
    aggregated_metrics_df: pd.DataFrame,
    daily_metrics_df: pd.DataFrame,
    system_summary_df: pd.DataFrame,
    bus_voltages_df: pd.DataFrame,
    line_loading_df: pd.DataFrame,
    tipping_summary_df: pd.DataFrame,
    stranded_df: pd.DataFrame,
    deferred_df: pd.DataFrame,
    charging_events_df: pd.DataFrame,
    recovery_actions_df: pd.DataFrame,
    energy_balance_df: pd.DataFrame,
    agent_state_manifest_df: pd.DataFrame,
) -> dict[str, str]:
    # config_snapshot must reflect actual num_days / scenario, not a stale
    # hardcoded string. Derive mode dynamically.
    scenario_id = str(config_data.get("scenario_id", "ad_hoc"))
    num_days = int(config_data.get("simulation", {}).get("num_days", 0))
    config_data = dict(config_data)
    config_data["mode"] = f"{scenario_id}_{num_days}d"
    # Strip underscore-prefixed runtime objects (_relay_state, _shed_state, _current_day)
    # which are stashed at runtime and NOT JSON-serializable. They are internal-only
    # runtime state, never part of the reproducible-config snapshot.
    _serializable_config = {k: v for k, v in config_data.items() if not str(k).startswith("_")}
    # default-on behaviour switches are read with .get(key, default) and were invisible in
    # the snapshot. Record, for each, where a value was found (search order: charging_parameters, its exact_road_access
    # block, station_selection) or that the code default applies.
    _cp6 = dict(config_data.get("charging_parameters") or {}); _era6 = dict(_cp6.get("exact_road_access") or {}); _ss6 = dict(config_data.get("station_selection") or {})
    _defaults6 = {"causal_access_mode": "physical", "terminal_lookahead": True, "next_opportunity_is_next_trip": True, "same_node_access_km": 2.0,
                  "physical_access_max_km": 20.0, "physical_nearest_search": True, "depleted_tow_to_nearest_charger": True,
                  "return_to_plan_start": True, "terminal_stay_until_next_departure": True, "scheduler_load_balance_threshold_h": 0.0,
                  "scheduler_relocation_range_fraction": 0.5, "free_access_time_min_h": 5.0 / 60.0, "free_access_time_max_h": 0.0,
                  "same_node_station_transfer_min_h": 8.0 / 60.0, "same_node_station_transfer_max_h": 12.0 / 60.0,
                  "immobile_min_stay_h": 12.0, "stranded_soc_floor_percent": 5.0, "physical_relocation_bounded": True, "physical_relocation_candidates": 12, "immobile_relocate_wait_h": 0.25}
    _prov6 = {}
    for _k6, _d6 in _defaults6.items():
        _src6 = ("charging_parameters" if _k6 in _cp6 else "charging_parameters.exact_road_access" if _k6 in _era6
                 else "station_selection" if _k6 in _ss6 else "code_default")
        _prov6[_k6] = {"value": _cp6.get(_k6, _era6.get(_k6, _ss6.get(_k6, _d6))), "source": _src6, "code_default": _d6}
    _serializable_config["behaviour_switch_provenance"] = _prov6
    config_snapshot_path = results_root / "config_snapshot.json"
    config_snapshot_path.write_text(json.dumps(_serializable_config, indent=2, sort_keys=True), encoding="utf-8")
    output_frames = {
        "agent_day_traces.csv": traces_df,
        "station_queue_history.csv": station_history_df,
        "aggregated_metrics.csv": aggregated_metrics_df,
        "daily_metrics.csv": daily_metrics_df,
        "system_time_series.csv": system_summary_df,
        "bus_voltages.csv": bus_voltages_df,
        "line_loading.csv": line_loading_df,
        "tipping_summary.csv": tipping_summary_df,
        "stranded_events.csv": stranded_df,
        "deferred_events.csv": deferred_df,
        "charging_events.csv": charging_events_df,
        "energy_balance_per_bin.csv": energy_balance_df,
        "agent_timestep_state_partitions.csv": agent_state_manifest_df,
    }
    protection_rows = config_data.get("_protection_aware_trace_rows") or []
    if protection_rows:
        output_frames["protection_aware_serviceability.csv"] = pd.DataFrame(protection_rows)
    if recovery_actions_df is not None and not recovery_actions_df.empty:
        output_frames["recovery_actions.csv"] = recovery_actions_df
    output_paths = {}
    for filename, frame in output_frames.items():
        path = results_root / filename
        frame.to_csv(path, index=False, float_format="%.6f", lineterminator="\n")
        output_paths[filename.replace(".csv", "_path")] = str(path)
    output_paths["config_snapshot_path"] = str(config_snapshot_path)
    return output_paths

def _compute_energy_balance_frame(
    charging_events_df: pd.DataFrame,
    traces_df: pd.DataFrame,
    time_step_minutes: int,
    agent_capacity_by_id: dict[int, float],
) -> pd.DataFrame:
    """Per-bin energy-balance diagnostic.

    Checks that Σ delivered_kwh ≈ Σ (soc_gain × capacity) per (day, time_bin).
    Raises if |residual_rel| > tolerance_rel on any bin.
    """
    if charging_events_df is None or charging_events_df.empty:
        return pd.DataFrame(columns=[
            "day", "time_bin", "delivered_kwh", "soc_gain_kwh", "residual_kwh", "residual_rel"
        ])
    if traces_df is not None and not traces_df.empty and "charged_energy_kwh" in traces_df.columns:
        delivered_by_day = (
            charging_events_df.groupby("day", sort=True)["energy_kwh"]
            .sum()
            .astype(float)
        )
        trace_by_day = (
            traces_df.groupby("day", sort=True)["charged_energy_kwh"]
            .sum()
            .astype(float)
        )
        daily = pd.concat(
            [delivered_by_day.rename("delivered_kwh"), trace_by_day.rename("trace_charged_kwh")],
            axis=1,
        ).fillna(0.0)
        daily["residual_kwh"] = daily["delivered_kwh"] - daily["trace_charged_kwh"]
        magnitude = daily[["delivered_kwh", "trace_charged_kwh"]].abs().sum(axis=1).replace(0.0, 1.0)
        daily["residual_rel"] = daily["residual_kwh"].abs() / magnitude
        worst = float(daily["residual_rel"].max()) if not daily.empty else 0.0
        if worst > 1e-3:
            bad = daily[daily["residual_rel"] > 1e-3]
            raise AssertionError(
                "daily trace/event charge-energy mismatch. "
                f"max relative residual {worst:.3e} > tolerance 1.0e-03. "
                f"Offending days (up to 20):\n{bad.head(20)}"
            )
    df = charging_events_df.copy()
    # Map each event to a time_bin at its start_time_h.
    df["time_bin"] = (df["start_time_h"].astype(float) * 60.0 / float(time_step_minutes)).astype(int)
    df["delta_soc_percent"] = df["soc_after_charge_percent"].astype(float) - df["soc_before_charge_percent"].astype(float)
    df["battery_capacity_kwh"] = df["agent_id"].astype(int).map(agent_capacity_by_id).astype(float)
    df["soc_gain_kwh"] = df["delta_soc_percent"] / 100.0 * df["battery_capacity_kwh"]
    return compute_energy_balance(
        charging_events=df.rename(columns={"energy_kwh": "energy_kwh"}),
        soc_trace=df[["day", "time_bin", "delta_soc_percent", "battery_capacity_kwh"]],
        time_step_minutes=int(time_step_minutes),
    )

def _write_run_metadata(
    results_root: Path,
    config_data: dict,
    output_paths: dict[str, str],
    source_hashes: dict[str, str],
) -> Path:
    metadata_path = results_root / "run_metadata.json"
    output_sha256 = {}
    for key, path_str in output_paths.items():
        path = Path(path_str)
        if path.suffix == ".csv":
            output_sha256[path.name] = sha256_file(path)
        elif path.name == "config_snapshot.json":
            output_sha256[path.name] = sha256_file(path)
    if config_data.get("simulation", {}).get("execution_mode") == "chronological":
        for name in ("charging_requests.csv", "charging_service_segments.csv", "movement_events.csv", "routes.jsonl", "activity_intervals.csv", "battery_adjustments.csv", "driver_decision_timeline.csv", "grid_control_timeline.csv", "grid_interval_observations.jsonl", "causal_execution_manifest.json", "engine_source_at_start.zip", "input_config_at_start.json"):
            path = results_root / name
            if path.exists():output_sha256[name] = sha256_file(path)
    # 2026-05-18 (gate-caught, pre-existing, NOT an effect of the cross-midnight charge fix):
    # `_write_outputs` derives `mode` on a *local copy* of config_data, so
    # the original dict passed here lacks "mode" for any scenario whose
    # config has no explicit top-level `mode:` (e.g. the reconstructed
    # operational V5_B* YAMLs). Derive it here with the SAME formula
    # `_write_outputs` uses (faithful, identical value; provenance-only,
    # never affects simulation results). See OPTION1_DESIGN.md gate notes.
    _scenario_id = str(config_data.get("scenario_id", "ad_hoc"))
    _num_days = int(config_data.get("simulation", {}).get("num_days", 0))
    _mode = config_data.get("mode") or f"{_scenario_id}_{_num_days}d"
    source_manifest = config_data.get("_engine_source_manifest", {})
    from evcn import __version__
    if config_data.get("network", {}).get("source") == "berlin":
        cache = resolve_path(config_data["network"]["cache_dir"], project_root())
        for name in ("district_nodes.csv", "district_stations.csv", "district_links.csv", "all_pairs_shortest_paths.csv"):
            source_hashes[name] = sha256_file(cache/name)
        exact = config_data.get("charging_parameters", {}).get("exact_road_access", {})
        for key in ("sqlite", "links"):
            if key in exact: source_hashes["exact_road_"+key] = sha256_file(resolve_path(exact[key], project_root()))
    metadata = {
        "engine_version": __version__,
        "engine_source_sha256": hashlib.sha256(json.dumps(source_manifest, sort_keys=True).encode()).hexdigest(),
        "engine_source_manifest": source_manifest,
        "scenario_id": _scenario_id,
        "seed": int(config_data.get("seed", config_data.get("metadata", {}).get("seed", 0))),
        "mode": str(_mode),
        "python_version": platform.python_version(),
        "git_commit_hash": _git_commit_hash(),
        "source_sha256": source_hashes,
        "output_sha256": output_sha256,
    }
    metadata_path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
    return metadata_path

def _git_commit_hash() -> str | None:
    if not (project_root()/".git").exists():
        return None
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project_root(),
            capture_output=True,
            check=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    return completed.stdout.strip() or None

def _tariff_for_station_power(power_kw: float, station_row: dict, tariff_lookup: dict[str, float]) -> float:
    charger_class = str(station_row.get("charger_class", "")).upper()
    art = str(station_row.get("art", station_row.get("charger_type", ""))).upper()
    if power_kw < 50.0 or "AC" in charger_class or art == "AC":
        return float(tariff_lookup.get("public_ac_22kw", tariff_lookup.get("public_dc_50kw", 0.55)))
    if power_kw < 150.0:
        return float(tariff_lookup.get("public_dc_50kw", 0.55))
    if power_kw < 350.0:
        return float(tariff_lookup.get("public_dc_150kw", 0.65))
    return float(tariff_lookup.get("public_dc_350kw", 0.79))


def _base_profile_time_bin_count(base_load_profile_df: pd.DataFrame) -> int:
    if "bin_idx" in base_load_profile_df.columns:
        return int(base_load_profile_df["bin_idx"].nunique())
    return int(len(base_load_profile_df))


def _base_profile_total_for_bin(base_load_profile_df: pd.DataFrame, time_bin: int) -> float:
    if "bin_idx" in base_load_profile_df.columns and "base_load_mw" in base_load_profile_df.columns:
        rows = base_load_profile_df[base_load_profile_df["bin_idx"].astype(int) == int(time_bin)]
        return float(rows["base_load_mw"].sum())
    row = base_load_profile_df.iloc[int(time_bin)]
    return float(sum(float(row[col]) for col in base_load_profile_df.columns if str(col).startswith("bus_") and str(col).endswith("_mw")))



def _network_input_hash(config_data):
    """Hash consumed cache inputs; Berlin's unused city visualisation is optional."""
    cache=resolve_path(config_data['network']['cache_dir'],project_root())
    if config_data.get('network',{}).get('source')!='berlin':
        return sha256_file(cache/'city_network.json')
    names=['district_nodes.csv','district_links.csv','district_stations.csv',
        'all_pairs_shortest_paths.csv','network_summary.json','district_centers.csv','district_shortest_paths.csv']
    files={name:sha256_file(cache/name)for name in names}
    config_data['network_input_sha256']=files
    return hashlib.sha256(json.dumps(files,sort_keys=True,separators=(',',':')).encode()).hexdigest()
