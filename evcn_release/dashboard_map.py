"""Add the roads, charging stations, homes, workplaces and shops of the six district case to the results dashboard.

The dashboard draws the six district case with the district outlines only, because its road layout is adapted from the
Sioux Falls test network, which Transportation Networks for Research provides for academic research use without an open
licence; the software therefore leaves it out. This command builds the map, with the roads from the user's own copy of
the Sioux Falls files, in the way the six district runs build their road network at the start (the same check as the
examples of `reproduce`), and writes it to `evcn_dashboard/data/maps_six_local.js`. The dashboard then draws it.

The map holds, for each road node, its position on the dashboard map and its district; for each road, its two end nodes,
district, length and speed limit; for each of the 228 charging stations, its position, district, number of charging
points and power; and the number of homes of EV owners, workplaces and shops and other destinations at each road node
(from the population of the six district dataset). Map positions are the network coordinates relative to the centre of
the network, times 30, rounded to five decimals. Each charging station gets the power class that the simulator gives it
in the six district runs (shares of the example settings, seed of the example). The command checks the result against
checksums of the original map of the dashboard and writes nothing when they differ. It runs no simulation.
"""
from __future__ import annotations

import argparse
import base64
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile

PACKAGE = Path(__file__).resolve().parent
REFERENCE = PACKAGE / "resources" / "dashboard_map" / "six_district_map.json"
FILE_NAME = "maps_six_local.js"
DATA_NAME = "maps_six_local"
PROFILE = "six-district-normal"
SCALE = 30.0
PARTS = ("nodes", "edges", "stations", "places", "places_max")


def add_parser(sub) -> None:
    p = sub.add_parser("dashboard-map", help="Add the six district roads, charging stations, homes, workplaces and shops to the "
                                             "dashboard map, with the roads from your own copy of the Sioux Falls files; runs no simulation.")
    data = p.add_mutually_exclusive_group(required=True)
    data.add_argument("--dataset-root", help="Six district dataset with the Sioux Falls files added by its source acquisition tool.")
    data.add_argument("--data-root", help="Compatible canonical data directory that holds the Sioux Falls files.")
    p.add_argument("--dashboard", help="Dashboard folder (the folder with index.html); default: evcn_dashboard of this source copy.")
    p.add_argument("--replace", action="store_true", help="Replace a map file of the dashboard that differs from the new one.")


def _dashboard(value) -> Path:
    folder = Path(value).expanduser().resolve() if value else PACKAGE.parent / "evcn_dashboard"
    if not (folder / "index.html").is_file() or not (folder / "data" / "maps_six.js").is_file():
        raise ValueError(f"No results dashboard in {folder}; name the dashboard folder with --dashboard.")
    return folder


def _rows(path: Path) -> list:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _flag(value) -> bool:
    return str(value).strip().lower() == "true"


def station_power_classes(count: int, shares: dict, seed: int) -> list:
    """Power class of each station in the order of its id, as the simulator assigns them."""
    import numpy as np
    rng = np.random.default_rng(seed)
    ordered = sorted(shares)
    counts, remaining = {}, count
    for power in ordered[:-1]:
        counts[power] = int(round(count * shares[power]))
        remaining -= counts[power]
    counts[ordered[-1]] = remaining
    assignment = []
    for power in ordered:
        assignment.extend([int(power)] * int(counts[power]))
    rng.shuffle(assignment)
    return assignment


def place_counts(population_csv: Path) -> tuple:
    """Homes, workplaces and shops at each road node, most frequent first, counted as the dashboard was built."""
    import pandas as pd
    table = pd.read_csv(population_csv, usecols=lambda name: name in {"home_node", "work_node", "shop_node"})
    places = {}
    for kind in ("home", "work", "shop"):
        column = kind + "_node"
        counts = table[column].dropna().astype(int).value_counts().to_dict() if column in table.columns else {}
        places[kind] = {str(int(node)): int(n) for node, n in counts.items()}
    return places, {kind: max(places[kind].values(), default=0) for kind in places}


def build_layer(network: Path, population_csv: Path, shares: dict, seed: int) -> dict:
    nodes_raw = _rows(network / "district_nodes.csv")
    xs = [float(r["x"]) for r in nodes_raw]
    ys = [float(r["y"]) for r in nodes_raw]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def position(x: float, y: float) -> tuple:
        return (x - cx) * SCALE, (y - cy) * SCALE

    where, nodes = {}, []
    for r in nodes_raw:
        node = int(r["node"])
        where[node] = position(float(r["x"]), float(r["y"]))
        nodes.append([node, round(where[node][0], 5), round(where[node][1], 5), int(r["district_id"])])
    edges = [[int(r["init_node"]), int(r["term_node"]), int(_flag(r.get("is_interdistrict", "False"))),
              int(r.get("district_id", 0) or 0), float(r.get("length_km", 0.0) or 0.0), float(r.get("speed_limit_kmh", 0.0) or 0.0)]
             for r in _rows(network / "district_links.csv") if int(r["init_node"]) in where and int(r["term_node"]) in where]
    stations_raw = sorted(_rows(network / "district_stations.csv"), key=lambda r: int(r["station_id"]))
    powers = station_power_classes(len(stations_raw), {int(k): float(v) for k, v in shares.items()}, seed)
    stations = []
    for r, power in zip(stations_raw, powers):
        node = int(r["node"])
        x, y = where[node] if node in where else position(float(r.get("x", 0.0)), float(r.get("y", 0.0)))
        stations.append([int(r["station_id"]), round(x, 5), round(y, 5), int(r["district_id"]), int(r.get("num_chargers", 1) or 1), power])
    places, places_max = place_counts(population_csv)
    return {"nodes": nodes, "edges": edges, "stations": stations, "places": places, "places_max": places_max}


def part_checksum(value, sort_keys: bool = False) -> str:
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), allow_nan=False, sort_keys=sort_keys).encode()).hexdigest()


def differing_parts(layer: dict, reference: dict) -> list:
    """Parts that differ from the original map; the counts per node are compared regardless of their order."""
    return [name for name in PARTS if part_checksum(layer.get(name), name == "places") != reference["parts"].get(name)]


def data_file_text(layer: dict) -> str:
    raw = json.dumps(layer, separators=(",", ":"), allow_nan=False).encode()
    payload = base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode()
    return f'EVCN_RECORDED.put("{DATA_NAME}","{payload}");\n'


def main(args) -> int:
    from .cli import select
    from .input_layout import InputLayout
    from .network_rebuild import build_checked_network
    target = _dashboard(args.dashboard) / "data" / FILE_NAME
    command = argparse.Namespace(command="prepare", profile=PROFILE, configuration=None, method=None, execution_setup=None,
                                 data_root=args.data_root, dataset_root=args.dataset_root, shared_dataset_root=None,
                                 output=None, override=None, model_options=None, recording_policy=None, raw=False, seed=None,
                                 sample=None, days=None, warmup_days=None, max_seconds=None)
    profile, configuration, source = select(command)
    command.configuration = str(source)
    sources = InputLayout(command, profile).resolve("data/sources")
    folder = Path(configuration["network"]["sioux_falls_dir"]).relative_to("data/sources")
    if not sources or not all((sources[0] / folder / name).is_file() for name in ("SiouxFalls_node.tntp", "SiouxFalls_net.tntp")):
        raise ValueError("The six district data hold no Sioux Falls files. Place them with the source acquisition tool of the "
                         "six district dataset (tools/source_acquisition/README.md) and run the command again.")
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="evcn_dashboard_map_") as scratch:
        network = build_checked_network(command, profile, configuration, Path(scratch))
        population = Path(scratch) / "workspace" / "runtime" / configuration["population_cache"]
        if not population.is_file():
            resolved = InputLayout(command, profile).resolve(configuration["population_cache"])
            if not resolved or not resolved[0].is_file():
                raise ValueError("The population of the six district dataset was not found: " + configuration["population_cache"])
            population = resolved[0]
        layer = build_layer(network, population, configuration["charging_parameters"]["public_dc_share_by_power_kw"],
                            int(configuration["seed"]))
    differ = differing_parts(layer, reference)
    if differ:
        raise ValueError("The map built from these files differs from the original map of the dashboard ("
                         + ", ".join(differ) + "); nothing was written.")
    text = data_file_text(layer)
    status = "written"
    if target.exists():
        if target.read_text(encoding="utf-8") == text:
            status = "unchanged, the dashboard already holds this map"
        elif not args.replace:
            raise ValueError(f"{target} exists and differs from the new map; add --replace to replace it.")
    if status == "written":
        temporary = target.with_name(target.name + ".partial")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, target)
    print(json.dumps({"dashboard_map": str(target), "status": status, "network_check": "passed",
                      "equal_to_the_original_dashboard_map": True,
                      "road_nodes": len(layer["nodes"]), "roads": len(layer["edges"]), "charging_stations": len(layer["stations"]),
                      "nodes_with_homes_workplaces_shops": {k: len(v) for k, v in layer["places"].items()}}, indent=2))
    return 0
