"""Check the 1,600 point six district network that a run builds at its start, for the examples of `reproduce`.

The six district dataset leaves out the 1,600 point network tables, because each run builds them at its start from the
Sioux Falls files. The examples that check `data/network_cache_ls2p0/city_network.json` against its original SHA-256 therefore
build the network first, in a temporary copy of the prepared run with the engine of the example, exactly as the run does
at its start, and then check it against the original:

* road links, distance lookup, district paths, `district_links.csv` and `all_pairs_shortest_paths.csv`, the nodes, stations
  and district centres without their map coordinates, and the network summary without the two values derived from the
  coordinates must be identical;
* the map coordinates (x and y of nodes, stations and district centres) and the two derived summary values may differ by
  less than 1e-12 (absolute), since the layout arithmetic can differ in the last digits between computers.

Any other difference stops the example. The stored reference holds checksums and, for each coordinate, only its residue
below 1e-12; the network itself is not redistributed. A network file supplied with the input data keeps the exact check.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT / "resources" / "network_reference" / "six_district_1600.json"
NETWORK_PATH = "data/network_cache_ls2p0/city_network.json"
COORDINATE_SECTIONS = ("nodes", "stations", "district_centers")
DERIVED_SUMMARY = ("shared_border_alignment_max_error", "shared_border_alignment_rmse")
_CHECKED: dict = {}
_BUILDING: set = set()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> str:
    return _sha(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=True).encode())


def coordinate_values(network: dict) -> list:
    values = []
    for section in COORDINATE_SECTIONS:
        for item in network[section]:
            values += [float(item["x"]), float(item["y"])]
    return values + [float(network["summary"][k]) for k in DERIVED_SUMMARY]


def exact_parts(network: dict) -> dict:
    parts = {"keys": canonical(sorted(network))}
    for section in network:
        if section in COORDINATE_SECTIONS:
            parts[section] = canonical([{k: v for k, v in item.items() if k not in ("x", "y")} for item in network[section]])
        elif section == "summary":
            parts[section] = canonical({k: v for k, v in network[section].items() if k not in DERIVED_SUMMARY})
        else:
            parts[section] = canonical(network[section])
    return parts


def coordinate_cells(values: list, residues: list, width: float) -> str:
    """Cell index of every value after removing its stored residue; equal cells mean a difference below width / 2."""
    return canonical([math.floor((v - r) / width) for v, r in zip(values, residues)])


def compare(cache_dir: Path, reference: dict) -> list:
    """Differences between a built network cache and the reference; an empty list means the network passes."""
    problems = []
    for name, want in reference["exact_files"].items():
        path = cache_dir / name
        if not path.is_file() or _sha(path.read_bytes()) != want:
            problems.append(f"{name} differs from the original")
    network = json.loads((cache_dir / "city_network.json").read_text(encoding="utf-8"))
    if sorted(network) != reference["sections"]:
        return problems + ["city_network.json has other sections than the original"]
    parts = exact_parts(network)
    for name, want in reference["exact_parts"].items():
        if parts.get(name) != want:
            problems.append(f"city_network.json: {name} differs from the original")
    values = coordinate_values(network)
    coords = reference["coordinates"]
    if len(values) != len(coords["residues"]):
        problems.append("city_network.json: the number of map coordinates differs from the original")
    elif coordinate_cells(values, coords["residues"], coords["cell_width"]) != coords["cells_sha256"]:
        problems.append(f"city_network.json: map coordinates differ from the original by {coords['tolerance']:g} or more")
    return problems


def _build(command, profile: dict, configuration: dict, scratch: Path) -> Path:
    """Prepare a temporary copy of the run and let its engine build the network as the run does at its start."""
    from .cli import prepare_workspace
    temporary = copy.copy(command)
    temporary.output = str(scratch / "workspace")
    runtime = prepare_workspace(temporary, profile, configuration, Path(command.configuration))
    cache = scratch / "built_network"
    worker = Path(__file__).resolve().parent / "network_build_worker.py"
    result = subprocess.run([sys.executable, "-B", str(worker), str(runtime), str(cache)], cwd=runtime,
                            capture_output=True, text=True, check=False)
    if result.returncode or not (cache / "city_network.json").is_file():
        raise ValueError("The six district network could not be built from the supplied Sioux Falls files: "
                         + (result.stderr.strip().splitlines() or ["no message"])[-1])
    return cache


def accept_built_network(item: dict, layout, command, profile: dict, configuration: dict) -> bool:
    """True when `item` is the 1,600 point network that the input data leave out and the network built at the start passes
    the check. Raises ValueError with the differences when it does not pass. Returns False in every other case, so that the
    exact checksum check of the caller applies."""
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    if item.get("engine_path") != NETWORK_PATH or item.get("sha256") != reference["original_sha256"]:
        return False
    resolved = layout.resolve(NETWORK_PATH)
    if resolved and resolved[0].exists():
        return False
    key = _key(profile, configuration)
    if key in _BUILDING:
        return True  # the temporary copy of this run is being prepared for the build; the outer call checks the network
    if key not in _CHECKED:
        with tempfile.TemporaryDirectory(prefix="evcn_network_check_") as scratch:
            build_checked_network(command, profile, configuration, Path(scratch))
    return True


def _key(profile: dict, configuration: dict) -> tuple:
    return (profile["implementation"], canonical({k: configuration.get(k) for k in ("network", "network_override")}))


def build_checked_network(command, profile: dict, configuration: dict, scratch: Path) -> Path:
    """Build the network in `scratch` as the run does at its start, check it against the original and return its folder.
    Raises ValueError with the differences when it does not pass."""
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    key = _key(profile, configuration)
    _BUILDING.add(key)
    try:
        cache = _build(command, profile, configuration, scratch)
    finally:
        _BUILDING.discard(key)
    problems = compare(cache, reference)
    if problems:
        raise ValueError("The six district network built at the start differs from the original: " + "; ".join(problems))
    _CHECKED[key] = True
    return cache
