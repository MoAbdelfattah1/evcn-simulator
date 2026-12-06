"""Build the six district network of a prepared run, as the run does at its start, into a separate folder.

Runs inside the prepared runtime with its own engine. It applies the `network_override` block of the scenario with the
statements of the engine's start (simulation/master.py) and then calls the engine's build_or_load_district_network with a
forced rebuild. No simulation takes place.
Usage: python network_build_worker.py <runtime directory> <new cache directory>
"""
import sys
from pathlib import Path

runtime, cache = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
sys.path.insert(0, str(runtime / "src"))
from evcn.config import load_config  # noqa: E402
from evcn.network.build_network import build_or_load_district_network  # noqa: E402

config_data = load_config(runtime / "scenario.json")
_net_override = config_data.get("network_override", {})
if _net_override:
    _cache_key = str(_net_override.get("force_rebuild_cache_key", "override"))
    _chg_override = _net_override.get("fixed_chargers_by_district_override") or {}
    _base_chargers = dict(config_data["network"].get("fixed_chargers_by_district", {}))
    if _chg_override:
        _base_chargers.update({str(k): int(v) for k, v in _chg_override.items()})
    config_data["network"] = {
        **config_data["network"],
        **{k: v for k, v in _net_override.items() if k not in ("force_rebuild_cache_key", "fixed_chargers_by_district_override")},
        "fixed_chargers_by_district": _base_chargers,
        "cache_dir": f"data/network_cache_{_cache_key}",
    }
if Path(config_data["network"]["cache_dir"]).name != "network_cache_ls2p0":
    raise SystemExit(f"This configuration builds {config_data['network']['cache_dir']}, not the 1,600 point network")
if cache.exists():
    raise SystemExit(f"{cache} exists")
build_or_load_district_network(config_data, cache_dir=cache, force_rebuild=True)
