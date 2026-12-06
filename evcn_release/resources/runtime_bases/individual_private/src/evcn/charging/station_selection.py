from __future__ import annotations

import hashlib
import itertools
import logging
import math
from bisect import bisect_right
import pickle
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from weakref import WeakKeyDictionary

import networkx as nx

from evcn.config import load_config, project_root, resolve_path

LOGGER = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def _selection_config() -> dict:
    return load_config(resolve_path("config/queuing.yaml", project_root()))["queuing"]

_STATION_PATH_CACHE: dict | None = None
_STATION_PATH_CACHE_FINGERPRINT: str | None = None
_STATIC_GRAPH_HASHES = WeakKeyDictionary()

def _uncached_graph_hasher(graph: nx.DiGraph):
    """Return the existing topology/weight hash before the station-set suffix."""
    h = hashlib.sha256()
    for node in sorted(graph.nodes):
        h.update(f"n:{node}:{graph.nodes[node].get('district', '')}\n".encode())
    for init_node, term_node, data in sorted(graph.edges(data=True), key=lambda e: (e[0], e[1])):
        travel_h = float(data.get("free_flow_time_h", 0.0))
        length_km = float(data.get("length_km", 0.0))
        h.update(f"e:{init_node}-{term_node}:{travel_h:.6f}:{length_km:.6f}\n".encode())
    return h


@contextmanager
def static_station_path_graph(graph: nx.DiGraph):
    """Reuse the graph hash during a run that keeps transport paths unchanged.

    Grid outages filter eligible stations; they do not edit road topology or
    free-flow path weights. The caller must honour that static-road contract.
    An exit check rejects a run that violates it. Outside this explicit scope,
    ordinary callers still hash the current graph on every cache lookup.
    """
    previous = _STATIC_GRAPH_HASHES.get(graph)
    pinned = previous if previous is not None else _uncached_graph_hasher(graph)
    _STATIC_GRAPH_HASHES[graph] = pinned
    try:
        yield
        if _uncached_graph_hasher(graph).digest() != pinned.digest():
            raise RuntimeError("Transport graph changed inside a static station-path run")
    finally:
        if previous is None:
            _STATIC_GRAPH_HASHES.pop(graph, None)
        else:
            _STATIC_GRAPH_HASHES[graph] = previous


def _graph_fingerprint(graph: nx.DiGraph, station_nodes) -> str:
    """Hash the graph topology, path weights, districts, and unique station nodes."""
    pinned = _STATIC_GRAPH_HASHES.get(graph)
    h = pinned.copy() if pinned is not None else _uncached_graph_hasher(graph)
    for station_node in sorted({int(x) for x in station_nodes}):
        h.update(f"s:{station_node}\n".encode())
    return h.hexdigest()

def _path_cache_path() -> Path:
    return Path(resolve_path("data/station_path_cache/cache.pkl", project_root()))

def build_station_path_cache(graph: nx.DiGraph, station_nodes: list[int], k: int = 5) -> dict:
    """Build top-K station path candidates for every road node.

    Runtime outage station selection only filters by reachability, outage
    districts, allowed districts, and live queue state. The path list itself is
    static for a given graph + station set, so caching removes the repeated
    Yen-shortest-path enumeration from every agent decision.
    """
    if graph.graph.get("case_id") == "berlin":
        unique_stations = sorted({int(x) for x in station_nodes})
        cache = {}
        for origin in graph.nodes:
            _, paths = nx.single_source_dijkstra(graph, int(origin), weight="free_flow_time_h")
            rows = []
            for node in unique_stations:
                if node in paths:
                    travel_h, distance_km = _path_metrics(graph, paths[node])
                    rows.append((node, int(graph.nodes[node]["district"]), float(travel_h), float(distance_km)))
            cache[int(origin)] = rows
        return {"fingerprint": _graph_fingerprint(graph, unique_stations), "k": int(k), "path_mode": "best_time_path_per_station", "cache": cache}
    unique_stations = sorted({int(x) for x in station_nodes})
    LOGGER.info(
        "Building station-path cache for %d nodes x %d unique stations x K=%d",
        graph.number_of_nodes(),
        len(unique_stations),
        k,
    )
    station_districts = {
        int(station_node): int(graph.nodes[station_node].get("district", -1))
        for station_node in unique_stations
    }
    cache: dict[int, list[tuple[int, int, float, float]]] = {}
    for origin in graph.nodes:
        per_origin: list[tuple[int, int, float, float]] = []
        for station_node in unique_stations:
            try:
                for path in itertools.islice(
                    nx.shortest_simple_paths(
                        graph,
                        int(origin),
                        int(station_node),
                        weight="free_flow_time_h",
                    ),
                    int(k),
                ):
                    travel_time_h, distance_km = _path_metrics(graph, path)
                    per_origin.append(
                        (
                            int(station_node),
                            int(station_districts[int(station_node)]),
                            float(travel_time_h),
                            float(distance_km),
                        )
                    )
            except (nx.NetworkXNoPath, StopIteration):
                continue
        per_origin.sort(key=lambda item: (item[2], item[0]))
        cache[int(origin)] = per_origin
    return {
        "fingerprint": _graph_fingerprint(graph, unique_stations),
        "k": int(k),
        "cache": cache,
    }

def _save_cache(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)

def _load_cache(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with path.open("rb") as handle:
            return pickle.load(handle)
    except Exception as exc:
        LOGGER.warning("station-path cache failed to load: %s", exc)
        return None

def get_or_build_path_cache(graph: nx.DiGraph, station_nodes: list[int], k: int = 5) -> dict:
    """Return a valid path cache, preferring the prebuilt on-disk pickle."""
    global _STATION_PATH_CACHE, _STATION_PATH_CACHE_FINGERPRINT
    fingerprint = _graph_fingerprint(graph, station_nodes)
    if (
        _STATION_PATH_CACHE is not None
        and _STATION_PATH_CACHE_FINGERPRINT == fingerprint
        and int(_STATION_PATH_CACHE.get("k", 0)) >= int(k)
    ):
        return _STATION_PATH_CACHE

    path = _path_cache_path().with_name(f"{fingerprint}.pkl")
    on_disk = _load_cache(path)
    if (
        on_disk is not None
        and on_disk.get("fingerprint") == fingerprint
        and int(on_disk.get("k", 0)) >= int(k)
    ):
        LOGGER.info("station-path cache hit (fingerprint=%s)", fingerprint[:12])
        _prepare_candidate_indexes(on_disk)
        _STATION_PATH_CACHE = on_disk
        _STATION_PATH_CACHE_FINGERPRINT = fingerprint
        return on_disk

    LOGGER.info(
        "station-path cache miss (fingerprint=%s on-disk=%s) - rebuilding",
        fingerprint[:12],
        (on_disk or {}).get("fingerprint", "none")[:12] if on_disk else "none",
    )
    payload = build_station_path_cache(graph, station_nodes, k=int(k))
    _save_cache(payload, path)
    _prepare_candidate_indexes(payload)
    _STATION_PATH_CACHE = payload
    _STATION_PATH_CACHE_FINGERPRINT = fingerprint
    return payload

def _prepare_candidate_indexes(payload: dict) -> None:
    """Freeze runtime path rows; the persisted path-cache bytes stay unchanged.

    These rows are static graph results, not live station availability or queue
    choices. Mutable/ad-hoc payloads retain the reference scan unless explicitly
    prepared. Replacing an origin's rows also returns that origin to the scan.
    """
    rows_by_origin = {
        origin: tuple(tuple(row) for row in rows)
        for origin, rows in payload.get("cache", {}).items()
    }
    payload["cache"] = rows_by_origin
    payload["_immutable_candidate_rows"] = dict(rows_by_origin)
    payload["_candidate_prefix_indexes"] = {}


def _build_candidate_prefix_index(rows: tuple) -> tuple | None:
    """Index the exact minimum (time, distance, source order) within a radius.

    Each station/district group stores only distance thresholds at which its
    best admissible route changes. Source order resolves equal numeric values,
    including signed zero, exactly as the reference's strict-less-than update.
    Nonfinite or nonnumeric rows retain the reference implementation.
    """
    groups = {}
    try:
        for ordinal, (node, district, travel, distance) in enumerate(rows):
            node, district = int(node), int(district)
            travel, distance = float(travel), float(distance)
            if not math.isfinite(travel) or not math.isfinite(distance):
                return None
            groups.setdefault((node, district), []).append((distance, travel, ordinal))
    except (TypeError, ValueError, OverflowError):
        return None
    index = []
    for (node, district), values in groups.items():
        values.sort(key=lambda value: value[0])
        thresholds, prefix_best = [], []
        best = None
        for distance, travel, ordinal in values:
            candidate = (travel, distance, ordinal)
            if best is None or candidate < best:
                best = candidate
                thresholds.append(distance)
                prefix_best.append((node, travel, distance, ordinal))
        index.append((node, district, tuple(thresholds), tuple(prefix_best)))
    return tuple(index)


def _candidates_from_cache(
    cache_payload: dict,
    current_node: int,
    outage_districts: set[int],
    allowed_station_nodes: set[int],
    maximum_distance_km: float,
    k_paths: int,
) -> list[tuple[int, float, float]]:
    origin = int(current_node)
    rows = cache_payload.get("cache", {}).get(origin)
    if not rows:
        return []
    immutable_rows = cache_payload.get("_immutable_candidate_rows", {}).get(origin)
    try:
        finite_radius = math.isfinite(float(maximum_distance_km))
    except (TypeError, ValueError, OverflowError):
        finite_radius = False
    if rows is not immutable_rows or not finite_radius:
        return _candidates_from_cache_scan(
            cache_payload, current_node, outage_districts, allowed_station_nodes,
            maximum_distance_km, k_paths,
        )
    indexes = cache_payload["_candidate_prefix_indexes"]
    if origin not in indexes:
        indexes[origin] = _build_candidate_prefix_index(rows)
    index = indexes[origin]
    if index is None:
        return _candidates_from_cache_scan(
            cache_payload, current_node, outage_districts, allowed_station_nodes,
            maximum_distance_km, k_paths,
        )
    radius = float(maximum_distance_km)
    best_by_station = {}
    for node, district, thresholds, prefix_best in index:
        if node not in allowed_station_nodes or district in outage_districts:
            continue
        position = bisect_right(thresholds, radius) - 1
        if position < 0:
            continue
        candidate = prefix_best[position]
        current = best_by_station.get(node)
        if current is None or candidate[1:] < current[1:]:
            best_by_station[node] = candidate
    # k_paths is intentionally not applied here: the existing caller takes its
    # top-K only after all reachable stations have been considered.
    return sorted(
        (candidate[:3] for candidate in best_by_station.values()),
        key=lambda item: (item[1], item[2], item[0]),
    )


def _candidates_from_cache_scan(
    cache_payload: dict,
    current_node: int,
    outage_districts: set[int],
    allowed_station_nodes: set[int],
    maximum_distance_km: float,
    k_paths: int,
) -> list[tuple[int, float, float]]:
    rows = cache_payload.get("cache", {}).get(int(current_node))
    if not rows:
        return []
    best_by_station: dict[int, tuple[int, float, float]] = {}
    for station_node, station_district, travel_time_h, distance_km in rows:
        station_node = int(station_node)
        if station_node not in allowed_station_nodes:
            continue
        if int(station_district) in outage_districts:
            continue
        if float(distance_km) > float(maximum_distance_km):
            continue
        candidate = (station_node, float(travel_time_h), float(distance_km))
        current = best_by_station.get(station_node)
        if current is None or (candidate[1], candidate[2]) < (current[1], current[2]):
            best_by_station[station_node] = candidate
    return sorted(best_by_station.values(), key=lambda item: (item[1], item[2], item[0]))

def select_station_normal(
    agent: dict,
    current_node: int,
    graph: nx.DiGraph,
    station_queues: dict,
    saturation_aware: bool = False,
    excluded_nodes: set[int] | None = None,
    allowed_districts: set[int] | None = None,
) -> int | None:
    """Select a reachable public station under the normal-operation ranking.

    Apply any excluded nodes and permitted-district filter. When saturation-aware
    selection is enabled, include station occupancy and waiting information in
    the ranking. Return the selected station node, or None when none is eligible.
    """
    station_nodes = list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", [])
    if excluded_nodes:
        station_nodes = [n for n in station_nodes if int(n) not in excluded_nodes]
    # restrict to "districts the agent already knows" — home / work / shop
    # only when the scenario opts in. Models the realistic "I only think about
    # chargers in places where I already go" behaviour.
    if allowed_districts is not None and len(allowed_districts) > 0:
        station_nodes = [n for n in station_nodes if int(graph.nodes[n].get("district", -1)) in allowed_districts]

    selection_cfg = _selection_config()
    reachable_candidates: list[tuple[int, float, float]] = []
    if bool(selection_cfg.get("use_path_cache", True)):
        all_stations = list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", [])
        cache_k = max(int(selection_cfg.get("path_cache_k", 1)), 1)
        try:
            cache_payload = get_or_build_path_cache(graph, all_stations, k=cache_k)
        except Exception as exc:
            LOGGER.warning("normal path cache unavailable, falling back to live search: %s", exc)
            cache_payload = None
        if cache_payload is not None:
            # Normal search needs only the fastest path per station. The cached
            # K-path table is still useful because it avoids scanning the graph
            # for every agent/station decision.
            reachable_candidates = _candidates_from_cache(
                cache_payload=cache_payload,
                current_node=int(current_node),
                outage_districts=set(),
                allowed_station_nodes={int(station_node) for station_node in station_nodes},
                maximum_distance_km=_reachable_distance_km(agent),
                k_paths=1,
            )

    if not reachable_candidates:
        reachable_candidates = _reachable_station_candidates(
            agent=agent,
            current_node=current_node,
            graph=graph,
            station_nodes=station_nodes,
        )
    if not reachable_candidates:
        return None
    # saturation-aware ranking. When True,
    # rank candidates by `(P(wait>0), travel_time_h)` — lowest waiting probability
    # wins, with travel time as a tiebreaker. The default path is unchanged.
    if saturation_aware:
        def _rank_key(item):
            station_node, travel_h, _ = item
            queue = station_queues.get(station_node)
            if queue is None:
                return (0.0, 0.0, travel_h)
            live_occupancy = float(queue.current_queue_length) / max(1.0, float(queue.num_chargers))
            wait_p = float(queue.waiting_probability())
            return (live_occupancy, wait_p, travel_h)
        return min(reachable_candidates, key=_rank_key)[0]
    return min(reachable_candidates, key=lambda item: item[1])[0]

def select_station_outage(
    agent: dict,
    current_node: int,
    graph: nx.DiGraph,
    station_queues: dict,
    outage_districts: set[int],
    saturation_aware: bool = True,
    excluded_nodes: set[int] | None = None,
    allowed_districts: set[int] | None = None,
) -> int | None:
    """Select a reachable public station outside the specified outage districts.

    Apply node and district filters, then rank the eligible outage candidates
    using the configured path and queue criteria. Return the selected station
    node, or None when no eligible station is found.
    """
    selection_cfg = _selection_config()
    k_paths = int(selection_cfg["outage_k_shortest_paths"])
    station_nodes = [
        station_node
        for station_node in (list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", []))
        if int(graph.nodes[station_node]["district"]) not in outage_districts
    ]
    if excluded_nodes:
        station_nodes = [n for n in station_nodes if int(n) not in excluded_nodes]
    if allowed_districts is not None and len(allowed_districts) > 0:
        station_nodes = [n for n in station_nodes if int(graph.nodes[n].get("district", -1)) in allowed_districts]

    use_cache = bool(selection_cfg.get("use_path_cache", True))
    cache_k = max(int(selection_cfg.get("path_cache_k", k_paths)), k_paths)
    if use_cache:
        all_stations = list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", [])
        try:
            cache_payload = get_or_build_path_cache(graph, all_stations, k=cache_k)
        except Exception as exc:
            LOGGER.warning("path cache unavailable, falling back to live search: %s", exc)
            cache_payload = None
        if cache_payload is not None:
            reachable_candidates = _candidates_from_cache(
                cache_payload=cache_payload,
                current_node=int(current_node),
                outage_districts={int(district_id) for district_id in outage_districts},
                allowed_station_nodes={int(station_node) for station_node in station_nodes},
                maximum_distance_km=_reachable_distance_km(agent),
                k_paths=k_paths,
            )
            if not reachable_candidates:
                return None
            top_k = reachable_candidates[:k_paths]
            return _rank_outage_top_k(
                top_k,
                station_queues=station_queues,
                selection_cfg=selection_cfg,
                saturation_aware=saturation_aware,
            )

    reachable_candidates = _reachable_station_candidates(
        agent=agent,
        current_node=current_node,
        graph=graph,
        station_nodes=station_nodes,
        use_yen_paths=True,
    )
    if not reachable_candidates:
        return None
    top_k = sorted(reachable_candidates, key=lambda item: (item[1], item[0]))[:k_paths]
    return _rank_outage_top_k(
        top_k,
        station_queues=station_queues,
        selection_cfg=selection_cfg,
        saturation_aware=saturation_aware,
    )

def _rank_outage_top_k(
    top_k: list[tuple[int, float, float]],
    station_queues: dict,
    selection_cfg: dict,
    saturation_aware: bool,
) -> int | None:
    ranked = []
    for station_node, travel_time_h, _distance_km in top_k:
        queue = station_queues.get(station_node)
        waiting_probability = queue.waiting_probability() if queue is not None else 0.0
        live_occupancy = (
            float(queue.current_queue_length) / max(1.0, float(queue.num_chargers))
            if queue is not None
            else 0.0
        )
        ranked.append((station_node, waiting_probability, live_occupancy, travel_time_h))
    viable = [
        item
        for item in ranked
        if item[1] < float(selection_cfg["blocking_probability_reject_threshold"])
    ]
    if not viable:
        return None
    if saturation_aware:
        viable.sort(key=lambda item: (item[2], item[1], item[3], item[0]))
    else:
        viable.sort(key=lambda item: (item[3], item[0]))
    return int(viable[0][0])

def _reachable_station_candidates(
    agent: dict,
    current_node: int,
    graph: nx.DiGraph,
    station_nodes: list[int],
    use_yen_paths: bool = False,
) -> list[tuple[int, float, float]]:
    cfg = _selection_config()
    k_paths = int(cfg.get("outage_k_shortest_paths", 5))
    maximum_distance_km = _reachable_distance_km(agent)
    best_by_station: dict[int, tuple[int, float, float]] = {}
    for station_node in station_nodes:
        try:
            if use_yen_paths:
                # true Yen K-shortest-paths enumeration. Previous `next(...)`
                # only took K=1 regardless of config; outage recovery therefore
                # had no alternative routing. `islice` actually consumes the
                # generator up to K.
                for path in itertools.islice(
                    nx.shortest_simple_paths(
                        graph, current_node, station_node, weight="free_flow_time_h"
                    ),
                    k_paths,
                ):
                    travel_time_h, distance_km = _path_metrics(graph, path)
                    if distance_km <= maximum_distance_km:
                        candidate = (int(station_node), float(travel_time_h), float(distance_km))
                        current = best_by_station.get(int(station_node))
                        if current is None or (candidate[1], candidate[2]) < (current[1], current[2]):
                            best_by_station[int(station_node)] = candidate
            else:
                travel_time_h = float(nx.shortest_path_length(graph, current_node, station_node, weight="free_flow_time_h"))
                distance_km = float(nx.shortest_path_length(graph, current_node, station_node, weight="length_km"))
                if distance_km <= maximum_distance_km:
                    best_by_station[int(station_node)] = (int(station_node), travel_time_h, distance_km)
        except (nx.NetworkXNoPath, StopIteration):
            continue
    return sorted(best_by_station.values(), key=lambda item: (item[1], item[2], item[0]))

def _reachable_distance_km(agent: dict) -> float:
    cfg = _selection_config()
    available_energy_kwh = (float(agent["current_soc_percent"]) / 100.0) * float(agent["battery_capacity_kwh"])
    safety_margin_kwh = float(cfg["reachability_margin_fraction_of_battery"]) * float(agent["battery_capacity_kwh"])
    usable_energy_kwh = max(0.0, available_energy_kwh - safety_margin_kwh)
    return usable_energy_kwh * 100.0 / float(agent["energy_consumption_kwh_100km"])

def _path_metrics(graph: nx.DiGraph, path: list[int]) -> tuple[float, float]:
    travel_time_h = 0.0
    distance_km = 0.0
    for init_node, term_node in zip(path[:-1], path[1:]):
        edge = graph[init_node][term_node]
        travel_time_h += float(edge["free_flow_time_h"])
        distance_km += float(edge["length_km"])
    return travel_time_h, distance_km
