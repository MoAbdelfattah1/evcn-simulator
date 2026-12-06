"""Create study records from a completed run without changing its dynamics.

The engine's files remain untouched. The derived directory identifies its raw
sources and the observation rules used for strandings, attempts and utilisation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


POLICY = "station-attempts"
STRANDING_COLUMNS = ["agent_id", "day", "time_h", "district_id", "node_id",
                     "location_label", "reason", "soc_percent"]
EPISODE_EVENT_COLUMNS = ["agent_id", "day", "district_id", "location_kind", "start_time_h",
                        "requested_start_time_h", "service_start_time_h", "queue_wait_h",
                        "original_station_id", "final_station_id"]
SUPPLY_LOSS = ("scheduled_outage", "home_power_outage", "work_power_outage", "load_shedding", "relay_isolation")
INVARIANT_FILES = ("movement_events.csv", "charging_events.csv", "energy_balance_per_bin.csv",
                   "bus_voltages.csv", "line_loading.csv", "system_time_series.csv",
                   "config_snapshot.json", "run_metadata.json")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def csv_path(directory: Path, name: str) -> Path:
    """Find the complete plain or gzip CSV; never substitute a slim schema."""
    for path in (directory / name, directory / (name + ".gz")):
        if path.is_file():
            return path
    raise ValueError(f"Required recording source is missing: {name}")


def _read(directory: Path, name: str, **kwargs):
    import pandas as pd
    return pd.read_csv(csv_path(directory, name), low_memory=False, **kwargs)


def rebuild_strandings(directory: Path, config: dict):
    """Keep the first qualifying trip end per agent/day, plus recorded idle rows.

    A qualifying trip ends below the configured critical SoC floor. Returning
    to the plan start qualifies only when it began at or above that floor.
    Horizon truncations are excluded. The observation does not stop the vehicle.
    """
    import numpy as np
    import pandas as pd
    cp = config.get("charging_parameters") or {}
    floor = float(cp.get("stranded_soc_floor_percent", (config.get("charging_parameters_override") or {}).get("stranded_soc_floor_percent", 5.0)))
    columns = ["agent_id", "day", "reason", "soc_start_percent", "soc_end_percent", "start_time_h",
               "end_time_h", "destination_district", "destination_node", "destination_label", "movement_outcome"]
    candidates = None
    for chunk in pd.read_csv(csv_path(directory, "movement_events.csv"), usecols=columns, low_memory=False, chunksize=250000):
        qualifying = ((chunk.reason == "activity_trip") |
                      ((chunk.reason == "return_to_plan_start") & (chunk.soc_start_percent >= floor)))
        low = chunk[qualifying & (chunk.movement_outcome != "simulation_horizon") & (chunk.soc_end_percent < floor)]
        if candidates is not None:
            low = pd.concat([candidates, low], ignore_index=True)
        candidates = low.sort_values(["agent_id", "day", "start_time_h", "end_time_h"], kind="mergesort").drop_duplicates(["agent_id", "day"], keep="first")
    if candidates is None:
        candidates = pd.DataFrame(columns=columns)
    rows = pd.DataFrame({"agent_id": candidates.agent_id.astype(int), "day": candidates.day.astype(int),
                         "time_h": candidates.end_time_h.astype(float), "district_id": candidates.destination_district.astype(int),
                         "node_id": candidates.destination_node.astype(int), "location_label": candidates.destination_label.astype(str),
                         "reason": np.where(candidates.soc_end_percent <= 0, "battery_depleted", "battery_critical_in_trip"),
                         "soc_percent": candidates.soc_end_percent.astype(float)})
    original = _read(directory, "stranded_events.csv")
    if original.empty:
        idle = pd.DataFrame(columns=STRANDING_COLUMNS)
    else:
        if not set(STRANDING_COLUMNS).issubset(original.columns):
            raise ValueError("Nonempty stranding records lack fields required by the observation policy.")
        idle = original[original.reason.astype(str).str.contains("idle")][STRANDING_COLUMNS]
    result = pd.concat([rows, idle], ignore_index=True).sort_values(["day", "time_h", "agent_id"], kind="mergesort")
    return result, {"critical_soc_floor_percent": floor, "trip_end_records": len(rows), "retained_idle_records": len(idle),
                    "original_records": len(original), "projection_rule": "first qualifying trip end per agent and plan day; idle records retained"}


def prepare_episode_attempts(directory: Path, deferred):
    """Apply the paper builder's parking-end and supply-loss conventions."""
    import numpy as np
    import pandas as pd
    attempts = deferred[deferred.reason != "simulation_horizon"].copy() if "reason" in deferred else deferred.copy()
    if len(attempts):
        movement = _read(directory, "movement_events.csv", usecols=["agent_id", "reason", "absolute_start_h"])
        departures = (movement[movement.reason == "activity_trip"][["agent_id", "absolute_start_h"]]
                      .rename(columns={"absolute_start_h": "next_dep"}).dropna().sort_values("next_dep"))
        attempts["t_abs"] = (attempts.day - 1) * 24.0 + pd.to_numeric(attempts.get("requested_start_time_h"), errors="coerce").fillna(attempts.time_h)
        attempts = pd.merge_asof(attempts.sort_values("t_abs"), departures, left_on="t_abs", right_on="next_dep",
                                 by="agent_id", direction="forward", allow_exact_matches=False)
        attempts["_parking_end_h"] = attempts.next_dep - (attempts.day - 1) * 24.0
        attempts = attempts.drop(columns=["t_abs", "next_dep"])
        attempts.loc[attempts.reason.isin(SUPPLY_LOSS), "_parking_end_h"] = np.nan
    return attempts


def served_utilisation(events, stations, aggregates, step_h: float = 0.5, efficiency: float = 0.9):
    """Calculate the supplied paper's served-request utilisation convention.

    Only public charging sessions count. A request is placed at station arrival;
    its requested duration includes the available window before queueing. This
    is an observation rule, separate from the raw all-request engine indicator.
    """
    import numpy as np
    import pandas as pd
    if events.empty:
        events = events.reindex(columns=list(set(events.columns) | {"location_kind", "station_id", "energy_needed_kwh",
                                    "requested_grid_power_kw", "available_charge_window_h", "queue_wait_h", "absolute_station_arrival_h"}))
    events = events[(events.location_kind == "public") & events.station_id.notna()].copy()
    events["station_id"] = events.station_id.astype(int)
    events["duration"] = np.minimum(events.energy_needed_kwh / (events.requested_grid_power_kw * efficiency),
                                     (events.available_charge_window_h + events.queue_wait_h.fillna(0)).clip(lower=0))
    bins_per_day = int(round(24.0 / step_h))
    total_bins = int(aggregates.day.max()) * bins_per_day
    events = events.sort_values("absolute_station_arrival_h", kind="mergesort")
    events["bin"] = np.floor(events.absolute_station_arrival_h / step_h).astype(int)
    events = events[(events.bin >= 0) & (events.bin < total_bins)]
    if stations.station_id.duplicated().any():
        raise ValueError("Station identifiers must be unique for utilisation.")
    indices = {int(station): i for i, station in enumerate(stations.station_id)}
    unknown = set(events.station_id) - set(indices)
    if unknown:
        raise ValueError("Charging events refer to stations outside the supplied inventory.")
    arrivals = np.zeros((len(stations), total_bins))
    service = np.ones((len(stations), total_bins))
    for station, group in events.groupby("station_id"):
        i = indices[station]
        bins, duration = group.bin.values, group.duration.values
        positive = duration > 0
        count = np.bincount(bins, minlength=total_bins)
        duration_sum = np.bincount(bins[positive], weights=duration[positive], minlength=total_bins)
        duration_count = np.bincount(bins[positive], minlength=total_bins)
        earlier_sum = np.concatenate([[0], np.cumsum(duration_sum)[:-1]])
        earlier_count = np.concatenate([[0], np.cumsum(duration_count)[:-1]])
        means = np.where(duration_count > 0, duration_sum / np.maximum(duration_count, 1),
                         np.where(earlier_count > 0, earlier_sum / np.maximum(earlier_count, 1), 1.0))
        arrivals[i] = count / step_h
        service[i] = 1.0 / means
    ports = stations.num_chargers.values[:, None]
    districts = stations.district_id.values
    utilisation = {d: arrivals[districts == d].sum(0) / (ports[districts == d] * service[districts == d]).sum(0)
                   for d in sorted(set(districts))}
    bins = ((aggregates.day - 1) * bins_per_day + aggregates.time_bin).values
    projected = np.array([utilisation[d][k] if d in utilisation else np.nan for d, k in zip(aggregates.district_id.values, bins)])
    output = aggregates.copy()
    output["uf_recorded_all_requests"] = output.uf
    output["uf"] = np.where(np.isfinite(projected), projected, output.uf)
    return output, {"served_public_sessions": len(events), "step_h": step_h, "efficiency": efficiency,
                    "original_indicator": "uf_recorded_all_requests", "selected_indicator": "uf"}


def project(directory: Path, output: Path, stations: Path) -> dict:
    """Write a new derived directory; never edit a completed engine run."""
    import pandas as pd
    from .result_metrics.charging_episodes import build_episodes, episode_metrics
    directory, output, stations = Path(directory).resolve(), Path(output).resolve(), Path(stations).resolve()
    if output == directory or directory.is_relative_to(output):
        raise ValueError("Derived records cannot replace the raw run or any of its parent directories.")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite an existing derived-results directory.")
    config = json.loads((directory / "config_snapshot.json").read_text())
    invariant = {}
    for name in INVARIANT_FILES:
        path = directory / name
        if not path.is_file() and (directory / (name + ".gz")).is_file():
            path = directory / (name + ".gz")
        if path.is_file():
            invariant[path.name] = file_sha256(path)
    output.mkdir(parents=True, exist_ok=True)
    stranded, stranding_info = rebuild_strandings(directory, config)
    stranded.to_csv(output / "stranded_events.csv", index=False, float_format="%.6f")
    deferred = _read(directory, "deferred_events.csv")
    if len(deferred) and "reason" not in deferred:
        raise ValueError("Nonempty deferred records lack their reason field.")
    remove = deferred.reason == "no_reachable_charger" if "reason" in deferred else pd.Series(False, index=deferred.index)
    deferred = deferred[~remove].copy()
    deferred.to_csv(output / "deferred_events.csv", index=False)
    event_columns = set(EPISODE_EVENT_COLUMNS) | {"station_id", "energy_needed_kwh", "requested_grid_power_kw",
                                                   "available_charge_window_h", "absolute_station_arrival_h"}
    events = _read(directory, "charging_events.csv", usecols=lambda column: column in event_columns)
    episode_events = events[[c for c in EPISODE_EVENT_COLUMNS if c in events]]
    episodes = build_episodes(episode_events, prepare_episode_attempts(directory, deferred), stranded)
    episodes.to_csv(output / "charging_episodes.csv.gz", index=False, compression="gzip")
    step_minutes = int((config.get("simulation") or {}).get("time_step_minutes", 30))
    episode_metrics(episodes, step_minutes).to_csv(output / "episode_metrics.csv", index=False)
    efficiency = float((config.get("charging_parameters") or {}).get("charge_efficiency",
                       (config.get("charging_parameters_override") or {}).get("charge_efficiency", 0.9)))
    aggregates, uf_info = served_utilisation(events, pd.read_csv(stations, usecols=["station_id", "district_id", "num_chargers"]),
                                              _read(directory, "aggregated_metrics.csv"), step_minutes / 60.0, efficiency)
    raw_service_names = {name: name + "_engine_raw" for name in ["r_conn", "wt_h"] if name in aggregates}
    aggregates = aggregates.rename(columns=raw_service_names)
    aggregates.to_csv(output / "aggregated_metrics.csv.gz", index=False, compression={"method": "gzip", "compresslevel": 3})
    from .result_metrics.simulator_service import write_indicators
    service_definition = write_indicators(directory, output)
    after = {name: file_sha256(directory / name) for name in invariant}
    if invariant != after:
        raise ValueError("A raw trajectory file changed while records were derived.")
    manifest = {"schema_version": 1, "recording_policy": POLICY, "raw_run": str(directory),
                "raw_engine_metadata": json.loads((directory / "run_metadata.json").read_text()) if (directory / "run_metadata.json").is_file() else None,
                "stranding": stranding_info, "removed_no_station_deferrals": int(remove.sum()),
                "episode_count": len(episodes), "utilisation": uf_info,
                "primary_service_file": "service_indicators.csv", "raw_engine_service_columns": raw_service_names,
                "service_reporting_grid": service_definition["reporting_grid"],
                "station_inventory_sha256": file_sha256(stations), "raw_invariant_sha256": invariant,
                "raw_trajectory_files_unchanged": True, "grid_replay_applied": False,
                "derived_sha256": {p.name: file_sha256(p) for p in sorted(output.iterdir()) if p.is_file()},
                "interpretation": "Derived observations only. Movement, charging, energy and raw electrical outputs remain unchanged. Extreme-grid replay is a separate calculation."}
    (output / "RECORDING_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
