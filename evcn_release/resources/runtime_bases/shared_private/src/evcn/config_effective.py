"""Materialize, hash and archive one effective rule set per simulation run.

materialize(config) recursively merges trip_chain and queuing settings with
the corresponding engine files. Direct agent-day options in
TRIP_CHAIN_SCENARIO_KNOBS and descriptive keys in TRIP_CHAIN_DESCRIPTIVE_KEYS
are kept separately; unknown rule keys are rejected. Fuzzy-rule changes use
fis_27rule_override rather than a scenario fis_rules block. The rule-set key
is the SHA-256 of the canonical effective blocks and the hashes of all rule
files and referenced source tables.

activate(record) makes the blocks and tables available to loaders. Tables
are cached by resolved path and file hash; derived lookups use the rule-set
key. Direct calls without an active rule set use the engine files.
opened_files() records the path and SHA-256 at opening. The master runner
archives these files in rule_files_at_start.zip and records them in
config_provenance.json and run_metadata.json. verify_unchanged(record)
checks at run end that the effective blocks have not changed.

The explicit rule_files_unmaterialized compatibility setting skips scenario
merging and rule-key rejection while still writing provenance records.
"""
from __future__ import annotations

import copy
import hashlib
import json
from functools import lru_cache
from pathlib import Path

ENGINE_RULE_FILES = {"trip_chain": ("config/trip_chain.yaml", "trip_chain"),
                     "fis_rules": ("config/fis_rules.yaml", None),
                     "queuing": ("config/queuing.yaml", "queuing")}
TRIP_CHAIN_TABLE_KEYS = ("start_time_source", "first_trip_start_source", "overall_hourly_source", "weekend_modifier_source")
# scenario trip_chain keys read directly by the agent day (simulation.agent_day) or the plan loader
TRIP_CHAIN_SCENARIO_KNOBS = ("weekend_work_probability", "o_chain_probability_multiplier", "d5_o_parking_multiplier",
                             "full_time_work_stay_mean_h", "return_to_plan_start", "terminal_stay_until_next_departure",
                             "source")
# scenario trip_chain keys present in production configs that only describe the data; recorded, never read, never an error
TRIP_CHAIN_DESCRIPTIVE_KEYS = ("distance_source", "executed_causal_route_basis", "use_matsim_leg_distance")

_ACTIVE: dict | None = None
_OPENED: dict = {}


def _sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _resolve(rel: str) -> Path:
    from evcn.config import project_root, resolve_path
    return Path(resolve_path(rel, project_root()))


@lru_cache(maxsize=None)
def _engine_file(rel: str, mtime_ns: int, size: int) -> dict:
    from evcn.config import load_config
    return load_config(_resolve(rel))


def engine_block(name: str) -> dict:
    """The engine file's block (cached by path, modification time and size, so an edited file is read again)."""
    rel, key = ENGINE_RULE_FILES[name]
    st = _resolve(rel).stat()
    data = _engine_file(rel, int(st.st_mtime_ns), int(st.st_size))
    return data if key is None else data[key]


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def materialize(config: dict, *, legacy_unmaterialized: bool = False) -> dict:
    """Effective rule set of a run (see the module docstring). Raises ValueError for refused scenario keys."""
    blocks = {name: copy.deepcopy(engine_block(name)) for name in ENGINE_RULE_FILES}
    scenario_tc = dict(config.get("trip_chain") or {})
    scenario_q = dict(config.get("queuing") or {})
    refused: list[str] = []
    if not legacy_unmaterialized:
        # a scenario rule value must have the type class of the engine rule it overrides
        from evcn.simulation.gridfix17 import check_types_against_defaults as _typed
        refused += [f"trip_chain.{x}" for x in _typed(blocks["trip_chain"], scenario_tc)]
        refused += [f"queuing.{x}" for x in _typed(blocks["queuing"], scenario_q)]
        yaml_tc = set(blocks["trip_chain"])
        for k in scenario_tc:
            if str(k).startswith("_") or k in TRIP_CHAIN_SCENARIO_KNOBS or k in TRIP_CHAIN_DESCRIPTIVE_KEYS or k in yaml_tc:
                continue
            refused.append(f"trip_chain.{k}")
        for k in scenario_q:
            if not str(k).startswith("_") and k not in blocks["queuing"]:
                refused.append(f"queuing.{k}")
        if config.get("fis_rules") is not None:
            refused.append("fis_rules (use fis_27rule_override for a per run change of the 27 rule system)")
        if refused:
            raise ValueError("gridfix8 (S48): scenario keys that no rule of the engine reads are refused: " + ", ".join(refused)
                             + f". trip_chain accepts the keys of config/trip_chain.yaml, {list(TRIP_CHAIN_SCENARIO_KNOBS)} "
                             f"and the descriptive {list(TRIP_CHAIN_DESCRIPTIVE_KEYS)}; queuing accepts the keys of "
                             f"config/queuing.yaml")
        blocks["trip_chain"] = _merge(blocks["trip_chain"], scenario_tc)  # yaml keys override; knobs and docs recorded
        blocks["queuing"] = _merge(blocks["queuing"], scenario_q)
    files = {}
    for name, (rel, _key) in ENGINE_RULE_FILES.items():
        files[rel] = _sha_file(_resolve(rel))
    tables = {}
    for k in TRIP_CHAIN_TABLE_KEYS:
        rel = blocks["trip_chain"].get(k)
        if rel:
            tables[str(rel)] = _sha_file(_resolve(str(rel)))
    key = hashlib.sha256((_canonical(blocks) + _canonical(files) + _canonical(tables)).encode()).hexdigest()
    return {"key": key, "blocks": blocks, "engine_files_sha256": files, "tables_sha256": tables,
            "scenario_blocks_merged": ([] if legacy_unmaterialized else
                                       [f"trip_chain.{k}" for k in scenario_tc] + [f"queuing.{k}" for k in scenario_q]),
            "legacy_unmaterialized": bool(legacy_unmaterialized)}


def activate(record: dict | None) -> None:
    """Install (or clear, with None) the effective rule set of the run."""
    global _ACTIVE
    _ACTIVE = record
    _OPENED.clear()


def active_key() -> str:
    return "engine_files" if _ACTIVE is None else str(_ACTIVE["key"])


def block(name: str) -> dict:
    if _ACTIVE is not None:
        return _ACTIVE["blocks"][name]
    return engine_block(name)


@lru_cache(maxsize=64)
def _read_table(path: str, sha: str):
    import pandas as pd
    return pd.read_csv(path, comment="#")


def table(rel: str):
    """A source table named by the effective rule set, cached by (resolved path, SHA-256); the opening is recorded."""
    rel = str(rel)
    path = _resolve(rel)
    if _ACTIVE is not None and rel in _ACTIVE["tables_sha256"]:
        sha = _ACTIVE["tables_sha256"][rel]
    else:
        sha = _sha_file(path)
    _OPENED.setdefault(str(path), sha)
    return _read_table(str(path), sha)


def note_opened(rel: str) -> None:
    path = _resolve(str(rel))
    _OPENED[str(path)] = _sha_file(path)


def opened_files() -> dict:
    return dict(_OPENED)


def verify_unchanged(record: dict) -> None:
    key = hashlib.sha256((_canonical(record["blocks"]) + _canonical(record["engine_files_sha256"])
                          + _canonical(record["tables_sha256"])).encode()).hexdigest()
    if key != record["key"]:
        raise RuntimeError("gridfix8 (S48): the effective rule set changed during the run")
    for rel, sha in record["engine_files_sha256"].items():
        if _sha_file(_resolve(rel)) != sha:
            raise RuntimeError(f"gridfix8 (S48): {rel} changed on disk during the run")
