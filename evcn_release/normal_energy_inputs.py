"""Check the source-specific future normal-energy input edition without a run."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .input_layout import InputLayout


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_configuration(configuration):
    from .execution_guards import _settings_sha
    reference = json.loads((Path(__file__).parent / "resources" / "study_configs" /
                            "berlin-future-energy-reference.json").read_text(encoding="utf-8"))
    if _settings_sha(configuration) != _settings_sha(reference):
        raise ValueError("The strict normal-energy reference requires its unchanged source-specific settings, seed, fleet and horizon. Use a separate custom profile for other experiments; no workspace was created.")


def _clean_cache_input(layout):
    supplied = layout.resolve("data/station_path_cache")
    if supplied:
        source, authority = supplied
        if source.is_symlink() or not source.resolve().is_relative_to(authority.resolve()):
            raise ValueError("The strict clean-cache route refuses an external or linked node-candidate cache.")
        if source.is_file() or (source.is_dir() and any(source.iterdir())):
            raise ValueError("The strict normal-energy reference refuses supplied node-candidate cache files. Start with an empty cache; the unchanged original builder creates its own cache only in the new runtime.")


def check_inputs(args, profile, configuration=None):
    if configuration is not None:
        validate_configuration(configuration)
    contract = json.loads((Path(__file__).parent / "resources" / "normal_energy_reference" /
                           "execution_input_contract.json").read_text(encoding="utf-8"))
    layout = InputLayout(args, profile)
    _clean_cache_input(layout)
    records, network = [], {}
    for expected in contract["expected_inputs"]:
        resolved = layout.resolve(expected["engine_path"])
        if not resolved or not resolved[0].is_file():
            raise ValueError("Missing original normal-energy reference input: " + expected["engine_path"])
        source, authority = resolved
        if source.is_symlink() or not source.resolve().is_relative_to(authority.resolve()):
            raise ValueError("Reference inputs must be independent files within the supplied dataset root.")
        actual = _sha(source)
        if actual != expected["sha256"]:
            raise ValueError("Original normal-energy reference input hash mismatch: " + expected["engine_path"])
        records.append({"engine_path": expected["engine_path"], "sha256": actual,
                        "matches": True, "identity_basis": expected["proof"]})
        if expected["engine_path"].startswith("data/network_cache_berlin_bnetza_SENATE_2030_full/"):
            network[Path(expected["engine_path"]).name] = actual
    network_hash = hashlib.sha256(json.dumps(network, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if network_hash != contract["network_cache_aggregate_sha256"]:
        raise ValueError("The seven-file original future network aggregate does not match its producing record.")
    return {"known_input_hashes_match": True, "files": records,
            "network_cache_aggregate_sha256": network_hash,
            "physical_execution_status": contract["physical_execution_status"],
            "unresolved": contract["unresolved"],
            "note": contract["known_input_edition_note"], "fresh_fleet_runs": 0,
            "node_candidate_cache_policy": "No supplied cache files; unchanged original builder may create a derived cache only in the isolated runtime.",
            "historical_cache_identity": "not established or claimed"}
