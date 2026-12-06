from __future__ import annotations

import hashlib
import itertools
import logging
import pickle
from functools import lru_cache
from pathlib import Path

import networkx as nx

from evcn.config import load_config, project_root, resolve_path
from evcn._pa_toggles import A2 as _PA_A2, A3 as _PA_A3, A6 as _PA_A6, A7 as _PA_A7, A8 as _PA_A8


# PA A7: the node -> district map is a static property of the graph. The original
# per call list comprehensions look up graph.nodes[n].get("district", -1) for every
# station node (about 100 lookups per decision through networkx node views). The
# map is built once per graph object (stored on graph.graph, so it lives exactly as
# long as the graph) with the same expression, so every filter sees the same ints.
# `_district_strict` mirrors graph.nodes[n]["district"] (KeyError when absent).
def _district_map(graph: nx.DiGraph) -> dict:
    m = graph.graph.get("_pa_district_of")
    if m is None:
        m = {n: int(graph.nodes[n].get("district", -1)) for n in graph.nodes}
        graph.graph["_pa_district_of"] = m
    return m


def _district_strict_map(graph: nx.DiGraph) -> dict:
    m = graph.graph.get("_pa_district_strict")
    if m is None:
        m = {n: int(graph.nodes[n]["district"]) for n in graph.nodes if "district" in graph.nodes[n]}
        graph.graph["_pa_district_strict"] = m
    return m


# PA A8: memo of nx.shortest_path_length(graph, u, v, weight) on the static graph,
# stored on graph.graph (dies with the graph). Dijkstra on an unchanged graph is
# deterministic, so a memo hit returns the identical float; a NetworkXNoPath
# outcome is memoised as a sentinel and re-raised, so the caller's except branch
# behaves identically.
_A8_NO_PATH = object()


def _spl_memo(graph: nx.DiGraph, u, v, weight: str) -> float:
    memo = graph.graph.get("_pa_spl_memo")
    if memo is None:
        memo = {}
        graph.graph["_pa_spl_memo"] = memo
    key = (u, v, weight)
    hit = memo.get(key)
    if hit is None:
        try:
            hit = nx.shortest_path_length(graph, u, v, weight=weight)
        except nx.NetworkXNoPath:
            memo[key] = _A8_NO_PATH
            raise
        memo[key] = hit
    elif hit is _A8_NO_PATH:
        raise nx.NetworkXNoPath(f"No path between {u} and {v}.")
    return hit

LOGGER = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def _selection_config() -> dict:
    return load_config(resolve_path("config/queuing.yaml", project_root()))["queuing"]

_STATION_PATH_CACHE: dict | None = None
_STATION_PATH_CACHE_FINGERPRINT: str | None = None

# PA A3: cache of the FILTERED candidate tuple keyed by every static filter
# (current_node, allowed station set, outage set, maximum_distance_km, k) and by the
# identity of the cache payload. The cached tuple is exactly the list
# _candidates_from_cache_impl would rebuild (same elements, same order); callers only
# read it (min, slice, iterate), so returning a shared immutable tuple is exact.
# master.py clears it at every day boundary (clear_candidate_cache) to bound memory.
_CANDIDATE_LIST_CACHE: dict = {}
_CANDIDATE_LIST_CACHE_PAYLOAD_ID: int | None = None
_CANDIDATE_STATS = {"hits": 0, "miss": 0, "hwm": 0, "clears": 0}


def candidate_cache_sizes() -> dict:
    return {"size": len(_CANDIDATE_LIST_CACHE), **_CANDIDATE_STATS}


def clear_candidate_cache() -> dict:
    sizes = {"size": len(_CANDIDATE_LIST_CACHE)}
    _CANDIDATE_LIST_CACHE.clear()
    _CANDIDATE_STATS["clears"] += 1
    return sizes

def _graph_fingerprint(graph: nx.DiGraph, station_nodes) -> str:
    """Hash the graph topology, path weights, districts, and unique station nodes."""
    h = hashlib.sha256()
    for node in sorted(graph.nodes):
        h.update(f"n:{node}:{graph.nodes[node].get('district', '')}\n".encode())
    for init_node, term_node, data in sorted(graph.edges(data=True), key=lambda e: (e[0], e[1])):
        travel_h = float(data.get("free_flow_time_h", 0.0))
        length_km = float(data.get("length_km", 0.0))
        h.update(f"e:{init_node}-{term_node}:{travel_h:.6f}:{length_km:.6f}\n".encode())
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

def _fingerprint_memoized(graph: nx.DiGraph, station_nodes) -> str:
    # PA A2: the graph is static within a run, so the sha256 over all nodes, edges
    # and stations is recomputed identically on every call. Memoise the digest on
    # graph.graph (lives exactly as long as the graph object; a new graph gives a
    # fresh dict and a fresh compute). The first call delegates to the UNCHANGED
    # _graph_fingerprint, so the stored digest is the one the original produces.
    if not _PA_A2:
        return _graph_fingerprint(graph, station_nodes)
    memo = graph.graph.get("_pa_fp_memo")
    if memo is not None:
        return memo
    fp = _graph_fingerprint(graph, station_nodes)
    graph.graph["_pa_fp_memo"] = fp
    return fp

def get_or_build_path_cache(graph: nx.DiGraph, station_nodes: list[int], k: int = 5) -> dict:
    """Return a valid path cache, preferring the prebuilt on-disk pickle."""
    global _STATION_PATH_CACHE, _STATION_PATH_CACHE_FINGERPRINT
    fingerprint = _fingerprint_memoized(graph, station_nodes)
    if (
        _STATION_PATH_CACHE is not None
        and _STATION_PATH_CACHE_FINGERPRINT == fingerprint
        and int(_STATION_PATH_CACHE.get("k", 0)) >= int(k)
    ):
        return _STATION_PATH_CACHE

    path = _path_cache_path()
    on_disk = _load_cache(path)
    if (
        on_disk is not None
        and on_disk.get("fingerprint") == fingerprint
        and int(on_disk.get("k", 0)) >= int(k)
    ):
        LOGGER.info("station-path cache hit (fingerprint=%s)", fingerprint[:12])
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
    _STATION_PATH_CACHE = payload
    _STATION_PATH_CACHE_FINGERPRINT = fingerprint
    return payload

def _candidates_from_cache(
    cache_payload: dict,
    current_node: int,
    outage_districts: set[int],
    allowed_station_nodes: set[int],
    maximum_distance_km: float,
    k_paths: int,
) -> list[tuple[int, float, float]]:
    if _PA_A3:
        global _CANDIDATE_LIST_CACHE_PAYLOAD_ID
        pid = id(cache_payload)
        if _CANDIDATE_LIST_CACHE_PAYLOAD_ID != pid:
            _CANDIDATE_LIST_CACHE.clear()
            _CANDIDATE_LIST_CACHE_PAYLOAD_ID = pid
        key = (
            int(current_node),
            frozenset(int(x) for x in allowed_station_nodes),
            frozenset(int(x) for x in outage_districts),
            float(maximum_distance_km),
            int(k_paths),
        )
        cached = _CANDIDATE_LIST_CACHE.get(key)
        if cached is not None:
            _CANDIDATE_STATS["hits"] += 1
            return cached
        built = tuple(_candidates_from_cache_impl(
            cache_payload, current_node, outage_districts,
            allowed_station_nodes, maximum_distance_km, k_paths,
        ))
        _CANDIDATE_LIST_CACHE[key] = built
        _CANDIDATE_STATS["miss"] += 1
        if len(_CANDIDATE_LIST_CACHE) > _CANDIDATE_STATS["hwm"]:
            _CANDIDATE_STATS["hwm"] = len(_CANDIDATE_LIST_CACHE)
        return built
    return _candidates_from_cache_impl(
        cache_payload, current_node, outage_districts,
        allowed_station_nodes, maximum_distance_km, k_paths,
    )

# PA A6: exact regrouping of the path rows. The original scan visits every row of
# the node (about 2,900 rows at k = 30), applies the three static filters, keeps the
# best (travel_time_h, distance_km) row per station and sorts the survivors by
# (travel, distance, station). Regrouped once per payload: for every node, one entry
# per station holding its district and its rows sorted by (travel, distance). The
# best row of a station within reach is then the FIRST row of its sorted list with
# distance_km <= maximum_distance_km (the minimum of the qualifying subset under the
# same lexicographic order; equal keys give equal tuples), and the final sort key
# (travel, distance, station) is a total order because station nodes are unique, so
# the returned list is identical element by element. The index is only built when
# every row holds finite floats and every station maps to one district; otherwise
# the original scan is used for that payload.
_A6_INDEX: dict | None = None
_A6_INDEX_PAYLOAD_ID: int | None = None
_A6_INDEX_OK: bool = False


def _a6_build_index(cache_payload: dict) -> dict | None:
    import math as _math
    cache = cache_payload.get("cache", {})
    index: dict = {}
    for node, rows in cache.items():
        district_of: dict[int, int] = {}
        groups: dict[int, list] = {}
        for station_node, station_district, travel_time_h, distance_km in rows:
            sn = int(station_node)
            d = int(station_district)
            tr = float(travel_time_h)
            dk = float(distance_km)
            if not (_math.isfinite(tr) and _math.isfinite(dk)):
                return None
            prev = district_of.get(sn)
            if prev is not None and prev != d:
                return None
            district_of[sn] = d
            lst = groups.get(sn)
            if lst is None:
                groups[sn] = [(tr, dk)]
            else:
                lst.append((tr, dk))
        index[node] = tuple((sn, district_of[sn], tuple(sorted(lst))) for sn, lst in groups.items())
    return index


def _a6_index_for(cache_payload: dict):
    global _A6_INDEX, _A6_INDEX_PAYLOAD_ID, _A6_INDEX_OK
    pid = id(cache_payload)
    if _A6_INDEX_PAYLOAD_ID != pid:
        _A6_INDEX = _a6_build_index(cache_payload)
        _A6_INDEX_OK = _A6_INDEX is not None
        _A6_INDEX_PAYLOAD_ID = pid
        LOGGER.info("[PA-A6] path index built: nodes=%d ok=%s", len(_A6_INDEX or {}), _A6_INDEX_OK)
    return _A6_INDEX if _A6_INDEX_OK else None


def _candidates_from_cache_impl(
    cache_payload: dict,
    current_node: int,
    outage_districts: set[int],
    allowed_station_nodes: set[int],
    maximum_distance_km: float,
    k_paths: int,
) -> list[tuple[int, float, float]]:
    if _PA_A6:
        index = _a6_index_for(cache_payload)
        if index is not None:
            groups = index.get(int(current_node))
            if not groups:
                return []
            max_km = float(maximum_distance_km)
            out: list[tuple[int, float, float]] = []
            for sn, d, lst in groups:
                if sn not in allowed_station_nodes:
                    continue
                if d in outage_districts:
                    continue
                for tr, dk in lst:
                    if dk > max_km:
                        continue
                    out.append((sn, tr, dk))
                    break
            out.sort(key=lambda item: (item[1], item[2], item[0]))
            return out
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
        if _PA_A7:
            _dm = _district_map(graph)
            station_nodes = [n for n in station_nodes if _dm[n] in allowed_districts]
        else:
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
    if _PA_A7:
        _ds = _district_strict_map(graph)
        station_nodes = [
            station_node
            for station_node in (list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", []))
            if (_ds[station_node] if station_node in _ds else int(graph.nodes[station_node]["district"])) not in outage_districts
        ]
    else:
        station_nodes = [
            station_node
            for station_node in (list(station_queues.keys()) if station_queues else graph.graph.get("station_nodes", []))
            if int(graph.nodes[station_node]["district"]) not in outage_districts
        ]
    if excluded_nodes:
        station_nodes = [n for n in station_nodes if int(n) not in excluded_nodes]
    if allowed_districts is not None and len(allowed_districts) > 0:
        if _PA_A7:
            _dm = _district_map(graph)
            station_nodes = [n for n in station_nodes if _dm[n] in allowed_districts]
        else:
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
            elif _PA_A8:
                travel_time_h = float(_spl_memo(graph, current_node, station_node, "free_flow_time_h"))
                distance_km = float(_spl_memo(graph, current_node, station_node, "length_km"))
                if distance_km <= maximum_distance_km:
                    best_by_station[int(station_node)] = (int(station_node), travel_time_h, distance_km)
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
