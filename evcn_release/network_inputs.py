"""Read-only structural checks for the prepared road and station tables.

These checks describe the cache format. They do not import a new network into
the simulator or establish that its electrical and mobility inputs are valid.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path


REQUIRED = {
    "district_nodes.csv": ("node", "district_id", "districts", "district_count", "district_type", "original_node", "original_nodes", "x", "y", "peak_load_mw", "activity_weight", "station_score", "gateway_degree", "is_shared_border", "is_station", "num_chargers", "station_count", "is_district_center"),
    "district_links.csv": ("init_node", "term_node", "district_id", "district_type", "length_km", "free_flow_time_h", "lanes", "capacity_vph", "total_capacity_vph", "speed_limit_kmh", "is_interdistrict", "district_membership", "bpr_alpha", "bpr_beta"),
    "district_stations.csv": ("station_id", "node", "district_id", "district_type", "original_node", "num_chargers", "x", "y", "station_score", "gateway_degree"),
    "district_centers.csv": ("district_id", "center_node", "district_type", "x", "y", "weighted_within_district_score"),
    "all_pairs_shortest_paths.csv": ("origin", "destination", "distance_km", "travel_time_h"),
    "district_shortest_paths.csv": ("origin_district", "destination_district", "origin_center_node", "destination_center_node", "distance_km", "travel_time_h"),
}
AUXILIARY = ("city_network.json", "network_summary.json", "shortest_paths.pkl")


def inspect(directory: Path, population: Path | None = None) -> dict:
    """Check table columns, unique identifiers, units and road-node references.

    No input is changed. Distances are kilometres, times hours, road capacities
    vehicles/hour and speeds kilometres/hour. Coordinates need a separately
    declared reference system; these checks do not infer one from the values.
    """
    directory = directory.expanduser().resolve()
    report = {"directory": str(directory), "scope": "Prepared road/station table structure; not network import, calibration or electrical validation.",
              "tables": {}, "errors": [], "notes": []}
    errors, tables = report["errors"], {}
    for name, columns in REQUIRED.items():
        path = directory / name
        if not path.is_file():
            errors.append(f"Missing required file: {name}")
            continue
        with path.open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream)
            missing = sorted(set(columns) - set(reader.fieldnames or []))
            if missing:
                errors.append(f"{name}: missing columns {missing}")
                continue
            tables[name] = list(reader)
        report["tables"][name] = {"rows": len(tables[name]), "required_columns": list(columns)}
    for name in AUXILIARY:
        if not (directory / name).is_file():
            errors.append(f"Missing required file: {name}")
    if len(tables) != len(REQUIRED):
        return report

    def integer(value, context):
        try:
            number = float(value)
            if not math.isfinite(number) or number != int(number):
                raise ValueError
            return int(number)
        except (ValueError, TypeError, OverflowError):
            errors.append(f"{context}: expected an integer, received {value!r}")
            return None

    def number(value, context, *, positive=False):
        try:
            result = float(value)
            if not math.isfinite(result) or (result <= 0 if positive else result < 0):
                raise ValueError
            return result
        except (ValueError, TypeError):
            errors.append(f"{context}: expected a finite {'positive' if positive else 'non-negative'} number, received {value!r}")
            return None

    nodes, members = set(), {}
    for line, row in enumerate(tables["district_nodes.csv"], 2):
        label = f"district_nodes.csv:{line}"
        node = integer(row["node"], label + " node")
        if node in nodes:
            errors.append(f"{label}: duplicate node {node}")
        nodes.add(node)
        group = {integer(v, label + " district") for v in (row["districts"] or "").split(";") if v.strip()}
        if not group:
            errors.append(f"{label}: districts must name at least one area")
        members[node] = group
        for key in ("x", "y"):
            try:
                if not math.isfinite(float(row[key])):
                    raise ValueError
            except (ValueError, TypeError):
                errors.append(f"{label}: {key} must be finite")
    nodes.discard(None)

    def check_node(row, key, context):
        node = integer(row[key], context + " " + key)
        if node is not None and node not in nodes:
            errors.append(f"{context}: unknown road node {node} in {key}")
        return node

    pairs = set()
    adjacency = {node: set() for node in nodes}
    for line, row in enumerate(tables["district_links.csv"], 2):
        label = f"district_links.csv:{line}"
        u, v = check_node(row, "init_node", label), check_node(row, "term_node", label)
        if (u, v) in pairs:
            errors.append(f"{label}: repeated directed link {u}->{v}; the current graph format is DiGraph")
        pairs.add((u, v))
        if u in nodes and v in nodes:
            adjacency[u].add(v)
            adjacency[v].add(u)
        for key in ("length_km", "free_flow_time_h", "capacity_vph", "total_capacity_vph", "speed_limit_kmh"):
            number(row[key], label + " " + key, positive=True)
        lanes = integer(row["lanes"], label + " lanes")
        if lanes is not None and lanes < 1:
            errors.append(f"{label}: lanes must be positive")
    stations = set()
    for line, row in enumerate(tables["district_stations.csv"], 2):
        label = f"district_stations.csv:{line}"
        sid = integer(row["station_id"], label + " station_id")
        if sid in stations:
            errors.append(f"{label}: duplicate station_id {sid}")
        stations.add(sid)
        node = check_node(row, "node", label)
        district = integer(row["district_id"], label + " district_id")
        if node in members and district not in members[node]:
            errors.append(f"{label}: station district is absent from its road node membership")
        ports = integer(row["num_chargers"], label + " num_chargers")
        if ports is not None and ports < 1:
            errors.append(f"{label}: num_chargers must be positive")
    for name, keys in [("district_centers.csv", ("center_node",)), ("all_pairs_shortest_paths.csv", ("origin", "destination")), ("district_shortest_paths.csv", ("origin_center_node", "destination_center_node"))]:
        for line, row in enumerate(tables[name], 2):
            for key in keys:
                check_node(row, key, f"{name}:{line}")
            for key in ("distance_km", "travel_time_h"):
                if key in row:
                    number(row[key], f"{name}:{line} {key}")
    remaining, components = set(nodes), 0
    while remaining:
        components += 1
        stack = [remaining.pop()]
        while stack:
            for node in adjacency[stack.pop()] & remaining:
                remaining.remove(node)
                stack.append(node)
    report["weakly_connected_components"] = components
    if components > 1:
        report["notes"].append("The road graph has multiple weak components; verify intended trip and station reachability.")
    if population:
        with population.expanduser().open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream)
            keys = [key for key in ("home_node", "work_node") if key in (reader.fieldnames or [])]
            if not keys:
                errors.append("Population has no home_node/work_node columns to check")
            for line, row in enumerate(reader, 2):
                for key in keys:
                    if (row[key] or "").strip().lower() not in ("", "nan", "none", "null"):
                        check_node(row, key, f"population:{line}")
    report["notes"].append("Binary route-cache content, full route reachability, population plans and grid mappings require their separate checks.")
    return report
