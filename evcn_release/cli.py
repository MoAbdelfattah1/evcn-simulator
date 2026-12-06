"""Select model settings, check inputs and start a simulation in a new directory.

Listing examples and checking paths do not import the numerical simulation code.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
from importlib import metadata as package_metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from .input_layout import InputLayout
from .runtime import reconstruct_runtime, setup_file, verify_all_setups
from . import __version__

ROOT = Path(__file__).resolve().parent / "resources"
METHODS = {
    "chronological-shared-sites": "chronological_shared_sites",
    "chronological-individual-sites": "chronological_individual_sites",
    "daily-activity": "daily_activity_reference",
}
EXECUTION_SETUPS = {
    "chronological-city-energy-reference": ("chronological_city_energy_reference", "chronological-individual-sites"),
    "chronological-private-capacity": ("chronological_shared_sites", "chronological-shared-sites"),
    "chronological-private-capacity-baseline": ("chronological_assessment", "chronological-shared-sites"),
    "chronological-city-shared-sites": ("chronological_shared_city", "chronological-shared-sites"),
    "chronological-individual-private": ("chronological_individual_sites", "chronological-individual-sites"),
    "chronological-individual-private-compact": ("chronological_individual_compact", "chronological-individual-sites"),
    "chronological-city": ("chronological_city_reference", "chronological-individual-sites"),
    "daily-activities": ("daily_activity_reference", "daily-activity"),
    "daily-activities-controls": ("daily_activity_controls_reference", "daily-activity"),
    "daily-activities-controls-replicates": ("daily_activity_controls_replicates", "daily-activity"),
    "daily-activities-controls-historical": ("daily_activity_controls_historical", "daily-activity"),
}
OUTPUT_KEYS = {"results_dir", "output_dir", "path_cache_output"}
MODEL_OPTIONS = {
    "private_charging_decision": ("variant_private_deterministic", {"threshold": True, "fuzzy_willingness": False}),
    "anticipate_later_home_charging": ("variant_no_future_home_deferral", {True: False, False: True}),
    "post_response_queue_patience": ("variant_dev44_patience_persist", {"persistent_soc_bands": True, "response_window_only": False}),
    "public_station_choice": ("variant_free_saturation_aware", {"occupancy_aware": True, "nearest_drive_time": False}),
}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        result[key] = merge(result[key], value) if isinstance(value, dict) and isinstance(result.get(key), dict) else copy.deepcopy(value)
    return result


def load_mapping(path: Path) -> dict:
    try:
        result = read_json(path)
    except json.JSONDecodeError:
        try:
            import yaml
        except ImportError as exc:
            raise ValueError(f"{path.name} needs PyYAML; use JSON or the documented environment.") from exc
        result = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError(f"Expected a configuration mapping: {path}")
    return result


def profile_catalog() -> dict:
    """Read example definitions and aliases for earlier command names."""
    return read_json(ROOT / "profiles.json")


def select(args) -> tuple[dict, dict, Path]:
    profiles = profile_catalog()["profiles"]
    if args.configuration:
        if args.execution_setup:
            implementation, method = EXECUTION_SETUPS[args.execution_setup]
        else:
            method = args.method or "chronological-shared-sites"
            implementation = METHODS[method]
        profile = {"id": "external-settings", "title": "External settings", "method": method,
                   "implementation": implementation, "execution_setup": args.execution_setup,
                   "reproduction_status": "External settings; reproduction depends on matching source, configuration and input data."}
        source = Path(args.configuration).expanduser().resolve()
    else:
        requested = args.profile or profile_catalog()["default_profile"]
        key = profile_catalog().get("aliases", {}).get(requested, requested)
        if key not in profiles:
            raise ValueError(f"Unknown profile {key!r}. Run 'profiles' for available choices.")
        profile = dict(profiles[key], requested_profile=requested)
        if args.execution_setup:
            raise ValueError("--execution-setup is used with --configuration. An example already selects its matching calculation.")
        if args.method and args.method != profile["method"]:
            raise ValueError("This example selects its matching calculation. Use --configuration for a different method.")
        source = ROOT / profile["configuration"]
    cfg = load_mapping(source)
    if getattr(args, "command", None) in {"prepare", "run"}:
        from .execution_guards import prepare_execution_configuration
        cfg = prepare_execution_configuration(cfg, profile["implementation"])
    if args.override:
        cfg = merge(cfg, load_mapping(Path(args.override).expanduser().resolve()))
    if args.model_options:
        if profile["implementation"] not in {"chronological_shared_sites", "chronological_shared_city"}:
            raise ValueError("These model options require chronological-shared-sites. Choose a compatible example or custom configuration.")
        options = load_mapping(Path(args.model_options).expanduser().resolve())
        unknown = sorted(set(options) - set(MODEL_OPTIONS))
        if unknown:
            raise ValueError(f"Unknown model options: {unknown}. See docs/MODEL_OPTIONS.md.")
        charging = cfg.setdefault("charging_parameters_override", {})
        if "public_station_choice" in options and charging.get("causal_access_mode", cfg.get("charging_parameters", {}).get("causal_access_mode")) != "free":
            raise ValueError("public_station_choice is supported only with causal_access_mode='free'. The saved reference access routine is preserved unchanged; no ineffective option is silently accepted.")
        for key, value in options.items():
            target, values = MODEL_OPTIONS[key]
            if key == "anticipate_later_home_charging" and not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false.")
            if not isinstance(value, (str, bool)) or value not in values:
                raise ValueError(f"Unsupported value for {key}: {value!r}; expected {list(values)}.")
            charging[target] = values[value]
    if getattr(args, "command", None) in {"prepare", "run"}:
        from .execution_guards import validate_execution_configuration
        validate_execution_configuration(cfg, profile["implementation"])
    if args.seed is not None:
        cfg["seed"] = args.seed
    if args.sample is not None:
        if args.sample <= 0:
            raise ValueError("--sample must be positive.")
        cfg.update(population_sample_size=args.sample, run_mode="smoke", allow_small_sample=True,
                   scale_sample_to_population=False, scale_power_loads=False)
    if args.days is not None:
        if args.days <= 0:
            raise ValueError("--days must be positive.")
        cfg.setdefault("simulation", {})["num_days"] = args.days
    if args.warmup_days is not None:
        cfg.setdefault("simulation", {})["warmup_days"] = args.warmup_days
    if bool((cfg.get("evcar") or {}).get("enabled", False)):
        raise ValueError("Enabled EVCAR recovery is provided by the separate recovery-system package. This simulator interface preserves only the disabled recovery path used by its selected studies.")
    expected_mode = "legacy_daily" if profile["method"] == "daily-activity" else "chronological"
    configured_mode = (cfg.get("simulation") or {}).get("execution_mode")
    if configured_mode is None and expected_mode == "chronological":
        raise ValueError("Chronological execution must be explicit: set simulation.execution_mode='chronological' in your configuration.")
    if configured_mode is not None and configured_mode != expected_mode:
        raise ValueError(f"The selected method requires execution_mode={expected_mode!r}; the configuration names {configured_mode!r}. Choose a matching method and configuration explicitly.")
    if args.sample is not None or args.days is not None or args.warmup_days is not None or args.override or args.model_options or args.seed is not None:
        profile = dict(profile, reproduction_status="Explicitly modified configuration; not an exact saved study run.")
    policy = getattr(args, "recording_policy", None) or ("station-attempts" if profile["implementation"] in {"chronological_shared_sites", "chronological_shared_city"} else "raw")
    if policy == "station-attempts" and profile["implementation"] not in {"chronological_shared_sites", "chronological_shared_city"}:
        raise ValueError("The station-attempts recording policy requires chronological-shared-sites. Earlier execution choices preserve their original records.")
    profile["recording_policy"] = policy
    return profile, cfg, source


def data_references(value, key="") -> set[str]:
    if isinstance(value, dict):
        return set().union(*(data_references(v, k) for k, v in value.items())) if value else set()
    if isinstance(value, list):
        return set().union(*(data_references(v, key) for v in value)) if value else set()
    if isinstance(value, str) and value.startswith("data/") and key not in OUTPUT_KEYS and not any(c in value for c in ["\n", " "]):
        path = Path(value)
        if ".." in path.parts:
            raise ValueError(f"Input path escapes the data root: {value}")
        return {path.as_posix()}
    return set()


def required_references(implementation: str, cfg: dict) -> set[str]:
    base_file = setup_file(implementation, "config/base.yaml")
    effective = merge(load_mapping(base_file), cfg) if base_file else cfg
    refs = data_references(effective)
    # These rule files are opened by the existing implementations. Their data
    # tables remain relative to an isolated runtime root, exactly as before.
    for name in ["charging.yaml", "trip_chain.yaml", "queuing.yaml", "fis_rules.yaml"]:
        file = setup_file(implementation, "config/" + name)
        if file:
            refs |= data_references(load_mapping(file))
    return refs


def inspect_inputs(profile: dict, cfg: dict, layout: InputLayout) -> dict:
    implementation = profile["implementation"]
    references = sorted(required_references(implementation, cfg))
    inputs = []
    for path in references:
        resolved = layout.resolve(path)
        inputs.append({"path": path, "available": bool(resolved and resolved[0].exists()),
                       "bound_source": str(resolved[0]) if resolved else None})
    return {"profile": profile["id"], "method": profile["method"],
            "title": profile["title"], "reproduction_status": profile["reproduction_status"],
            "input_layout": layout.description(), "inputs": inputs,
            "optional_route_cache_supplied": bool(layout.resolve("data/station_path_cache") and layout.resolve("data/station_path_cache")[0].exists()),
            "note": "File availability only. Some listed engine defaults are superseded by a saved scenario; this is not scientific validation."}


def copy_input(source: Path, destination: Path, data_root: Path, copied: dict) -> None:
    if source.is_symlink() or not source.resolve().is_relative_to(data_root.resolve()):
        raise ValueError(f"Input symlink or path outside the supplied data root is not accepted: {source}")
    if source.is_dir():
        for item in sorted(source.iterdir()):
            copy_input(item, destination / item.name, data_root, copied)
    elif source.is_file():
        if destination.exists():
            if sha256(source) != sha256(destination):
                raise ValueError(f"Input copy collision at {destination}")
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        digest = sha256(source)
        if sha256(destination) != digest:
            raise ValueError(f"Input copy failed its hash check: {source}")
        copied[str(source.relative_to(data_root))] = {"sha256": digest, "bytes": source.stat().st_size}


def prepare_workspace(args, profile: dict, cfg: dict, source: Path) -> Path:
    from .execution_guards import validate_preparation_inputs
    validate_preparation_inputs(args, profile, cfg)
    if not args.output:
        raise ValueError("--output is required. Choose a new directory for this run.")
    out = Path(args.output).expanduser().resolve()
    if out == ROOT or ROOT.is_relative_to(out) or out.is_relative_to(ROOT):
        raise ValueError("The run output must not contain or overwrite the packaged implementations.")
    layout = InputLayout(args, profile)
    if not layout.roots or any(not root.is_dir() for root in layout.roots):
        raise ValueError("Supply an existing --data-root or --dataset-root; data are separate from code.")
    for root in layout.roots:
        if out == root or out.is_relative_to(root) or root.is_relative_to(out):
            raise ValueError("Keep the input data directory and the run output directory separate.")
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"Refusing to overwrite a nonempty run directory: {out}")
    out.mkdir(parents=True, exist_ok=True)
    runtime = out / "runtime"
    implementation = profile["implementation"]
    reconstruction = reconstruct_runtime(implementation, runtime)
    refs = required_references(implementation, cfg)
    copied = {}
    for path in sorted(refs, key=lambda item: (len(Path(item).parts), item)):
        relative = Path(path).relative_to("data")
        resolved = layout.resolve(path)
        if resolved and resolved[0].exists():
            copy_input(resolved[0], runtime / "data" / relative, resolved[1], copied)
    # Some existing decision and vehicle loaders use canonical source tables
    # rather than keys in a scenario. Copy the supplied small tabular sources,
    # never the population collection, source PDFs, or simulation results.
    for folder in ["sources", "station_path_cache"]:
        resolved = layout.resolve("data/" + folder)
        if resolved and resolved[0].exists():
            source_dir, authority = resolved
            for src in sorted(source_dir.rglob("*")):
                if src.is_file() and src.suffix.lower() in {".csv", ".json", ".pkl"}:
                    copy_input(src, runtime / "data" / folder / src.relative_to(source_dir), authority, copied)
    effective = copy.deepcopy(cfg)
    effective["results_dir"] = str(out / "results")
    (runtime / "scenario.json").write_text(json.dumps(effective, indent=2) + "\n", encoding="utf-8")
    (out / "input_configuration.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (out / "input_manifest.json").write_text(json.dumps(copied, indent=2) + "\n", encoding="utf-8")
    metadata = {"prepared_utc": datetime.now(timezone.utc).isoformat(), "profile": profile["id"],
                "requested_profile": profile.get("requested_profile", profile["id"]),
                "software_version": __version__,
                "title": profile["title"], "method": profile["method"],
                "recording_policy": profile["recording_policy"],
                "configuration_sha256": sha256(source), "reproduction_status": profile["reproduction_status"],
                "input_layout": layout.description(),
                "runtime_reconstruction": reconstruction,
                "runtime_source_sha256": {str(p.relative_to(runtime)): sha256(p)
                                          for p in sorted((runtime / "src").rglob("*.py"))},
                "packaging_changes": ["Execution in a private copy of the existing src/config tree.",
                                      "Referenced input files are copied with hashes; originals are not linked.",
                                      "results_dir redirected to this run directory."],
                "explicit_overrides": {k: getattr(args, k) for k in ["seed", "sample", "days", "warmup_days", "override", "model_options"]}}
    if implementation == "chronological_city_energy_reference":
        cache_dir = runtime / "data" / "station_path_cache"
        if cache_dir.exists() and any(cache_dir.iterdir()):
            raise ValueError("Preloaded node-candidate cache found in a strict clean-cache workspace; execution refused.")
        cache_dir.mkdir(parents=True, exist_ok=True)
        metadata["node_candidate_cache"] = {
            "mode": "fresh-original-builder", "preloaded_files": 0,
            "historical_cache_identity": "not established or claimed",
            "scope": "The unchanged original engine may create a derived fingerprint-named cache only in this private runtime."}
    versions = {}
    for name in ["numpy", "pandas", "networkx", "scipy", "pandapower", "PyYAML", "pyproj", "matplotlib", "tqdm", "numba"]:
        try:
            versions[name] = package_metadata.version(name)
        except package_metadata.PackageNotFoundError:
            versions[name] = None
    metadata["environment"] = {"python": sys.version, "executable": sys.executable,
                               "dependency_versions": versions,
                               "NUMBA_DISABLE_JIT": os.environ.get("NUMBA_DISABLE_JIT"),
                               "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
                               "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS")}
    (out / "execution_record.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return runtime


def execute(args, runtime: Path) -> int:
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE="1", MPLCONFIGDIR=str(runtime.parent / "cache" / "matplotlib"),
               NUMBA_CACHE_DIR=str(runtime.parent / "cache" / "numba"))
    command = [sys.executable, "-B", str(Path(__file__).resolve().parent / "worker.py"), str(runtime)]
    if args.command == "validate":
        command.append("--validate")
    print("Running the selected calculation in the new run directory.", flush=True)
    try:
        completed = subprocess.run(command, cwd=runtime, env=env, timeout=args.max_seconds, check=False)
        result = completed.returncode
    except subprocess.TimeoutExpired:
        print("The requested time limit was reached. Partial outputs remain in the run directory.", file=sys.stderr)
        result = 124
    record_file = runtime.parent / "execution_record.json"
    record = read_json(record_file)
    engine_result = result
    if result == 0 and args.command == "run" and record.get("recording_policy") == "station-attempts":
        from .recording import project
        from .reproduction import _selected_result_directory
        configuration = read_json(runtime / "scenario.json")
        raw_results = _selected_result_directory(runtime.parent / "results", configuration)
        selected_results = raw_results / "derived_results"
        try:
            effective = read_json(raw_results / "config_snapshot.json")
            station_file = runtime / effective["network"]["cache_dir"] / "district_stations.csv"
            report = project(raw_results, selected_results, station_file)
            record["selected_result_directory"] = str(selected_results)
            record["recording_manifest"] = str(selected_results / "RECORDING_MANIFEST.json")
            record["raw_trajectory_files_unchanged"] = report["raw_trajectory_files_unchanged"]
            print(f"Selected records and measurements: {selected_results}", flush=True)
            print("Original engine outputs remain unchanged in the parent results directory.", flush=True)
        except (ValueError, OSError) as exc:
            result = 2
            record["recording_error"] = str(exc)
            print(f"The engine completed, but derived recording failed: {exc}", file=sys.stderr)
    record.update(finished_utc=datetime.now(timezone.utc).isoformat(), returncode=result,
                  engine_returncode=engine_result,
                  action=args.command, scientific_campaign_reproduced=False)
    record_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return result


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="EVCN-Simulator: coupled EV travel, charging and grid simulation.")
    sub = p.add_subparsers(dest="command", required=True)
    catalogue = sub.add_parser("profiles", help="List the simulation examples and the examples that reproduce paper results.")
    catalogue.add_argument("--include-install-check", action="store_true", help="Also list the separate tiny installation check.")
    sub.add_parser("methods", help="Explain the supported execution choices.")
    sub.add_parser("verify", help="Check the packaged scientific source code against its supplied manifest of file hashes.")
    recording = sub.add_parser("record-results", help="Write the derived records found in derived_results/ for an existing finished run, without changing the run.")
    recording.add_argument("--run-directory", required=True)
    recording.add_argument("--station-table", required=True)
    recording.add_argument("--output", required=True)
    service = sub.add_parser("measure-service", help="Recalculate connection reliability and waiting time with the full rule of the simulator paper figure.")
    service.add_argument("--normal-run", required=True)
    service.add_argument("--outage-run", required=True)
    service.add_argument("--normal-records", help="Default: derived_results inside the normal run.")
    service.add_argument("--outage-records", help="Default: derived_results inside the outage run.")
    service.add_argument("--grid", choices=["paper", "clock"], default="paper",
                         help="Paper: both runs use the outage onset and original -12 to 96 h grid. Clock: common clock aligned half hours over the whole run.")
    service.add_argument("--group", action="append", default=[], help="Optional named pooled group, for example surrounding=1,3,4.")
    service.add_argument("--output", required=True)
    grid_replay = sub.add_parser("replay-grid", help="Replay stored electrical loads without rerunning vehicles or charging.")
    grid_replay.add_argument("--run-directory", required=True)
    grid_replay.add_argument("--runtime-directory", required=True, help="The isolated runtime directory prepared by this package.")
    grid_replay.add_argument("--mode", choices=["recorded", "isolated-area"], required=True)
    grid_replay.add_argument("--output", required=True)
    grid_replay.add_argument("--max-seconds", type=float, default=None)
    reproduction = sub.add_parser("reproduce", help="Reproduce a paper result with the code and settings that produced it.")
    choice = reproduction.add_mutually_exclusive_group(required=True)
    choice.add_argument("--list", action="store_true", help="List the available result comparisons.")
    choice.add_argument("--example", help="Result comparison to reproduce. berlin-future-normal-energy runs the current 2030 comparison; the earlier record has its own name, berlin-legacy-future-normal-energy.")
    data = reproduction.add_mutually_exclusive_group()
    data.add_argument("--dataset-root", help="Prepared six district or Berlin input package.")
    data.add_argument("--data-root", help="Compatible canonical data directory.")
    reproduction.add_argument("--shared-dataset-root")
    reproduction.add_argument("--output", help="New directory for run workspaces and the comparison report.")
    reproduction.add_argument("--prepare-only", action="store_true", help="Check inputs and prepare workspaces without simulating.")
    reproduction.add_argument("--results-map", help="JSON file that maps the run IDs of the comparison to existing result directories; analyse without simulating.")
    reproduction.add_argument("--recorded-measurement-root", help="Folder of compact saved measurements for an example whose name ends in recorded-measurements; never a raw run directory.")
    reproduction.add_argument("--check-recorded-reference", action="store_true", help="After calculation, compare the results with every supplied reference table and curve of the published results for that recorded-measurements example.")
    reproduction.add_argument("--max-seconds", type=float, help="Optional time limit for each new simulation.")
    reproduction.add_argument("--write-results-map-template", help="Write the run map template for the chosen Simulator comparison without running anything.")
    paper = sub.add_parser("analyse-paper", help="Recalculate all results of one paper from its saved measurements; runs no simulation.")
    paper.add_argument("--paper", choices=["simulator", "tipping-points", "operational-response"], required=True)
    paper.add_argument("--data-root", required=True, help="Folder of the saved measurements for the paper chosen with --paper, outside the software.")
    paper.add_argument("--partial-data-root", help="Operational Response only: folder with the two original partial charging measurement CSV files; default: the partial_charging folder beside --data-root.")
    paper.add_argument("--output", required=True, help="A new output directory; existing work is never overwritten.")
    paper.add_argument("--input-profile", choices=["retained-exact", "source-acquired-tntp-v1"], default="retained-exact", help="Simulator display tables only: retained-exact (default) uses the original tables saved with the results; source-acquired-tntp-v1 uses tables prepared from newly downloaded Sioux Falls files.")
    paper.add_argument("--case", choices=["both", "six-district"], default="both", help="Simulator only: six-district calculates the 15 six district Table 3 cells, the six district normal values and the Monte Carlo statistics without the Berlin inputs.")
    paper.add_argument("--check-reference", action="store_true", help="After calculation, compare the results with separately stored reference values.")
    from .monte_carlo import add_parser as add_monte_carlo_parser
    add_monte_carlo_parser(sub)
    from .dashboard_map import add_parser as add_dashboard_map_parser
    add_dashboard_map_parser(sub)
    inspect_network = sub.add_parser("inspect-network", help="Check the structure and identifiers of a prepared road/station cache.")
    inspect_network.add_argument("--network-directory", required=True)
    inspect_network.add_argument("--population", help="Optional CSV whose home/work nodes should be checked.")
    for name in ["show", "check", "prepare", "validate", "run"]:
        q = sub.add_parser(name)
        pick = q.add_mutually_exclusive_group()
        pick.add_argument("--profile", help="Configured example; default six-district-normal.")
        pick.add_argument("--configuration", help="Your own JSON or YAML scenario.")
        execution = q.add_mutually_exclusive_group()
        execution.add_argument("--method", choices=METHODS)
        execution.add_argument("--execution-setup", choices=EXECUTION_SETUPS,
                               help="Unchanged original execution setup for an external configuration; launches no campaign.")
        inputs = q.add_mutually_exclusive_group()
        inputs.add_argument("--data-root", help="Canonical directory containing sources/, population_cache/, and network caches.")
        inputs.add_argument("--dataset-root", help="Prepared data package containing INPUT_PATH_CONTRACT.json.")
        q.add_argument("--shared-dataset-root", help="Six district input package supplying compatible source tables for the Berlin case.")
        q.add_argument("--output", help="A new, separate output directory.")
        q.add_argument("--override", help="Explicit JSON/YAML overrides merged over the chosen scenario.")
        q.add_argument("--model-options", help="JSON/YAML file that chooses existing model options by their scientific names.")
        q.add_argument("--recording-policy", choices=["station-attempts", "raw"],
                       help="Which records to write after the simulation; by default, the chronological shared site method writes the station attempt records automatically and keeps the raw outputs.")
        q.add_argument("--raw", action="store_true", help="For show: print the underlying compatibility configuration instead of the summary.")
        q.add_argument("--seed", type=int)
        q.add_argument("--sample", type=int, help="Run only this number of drivers; the run is marked as a test run.")
        q.add_argument("--days", type=int, help="Override the number of simulated days.")
        q.add_argument("--warmup-days", type=int, help="Override the number of warm up days; never shortened silently.")
        q.add_argument("--max-seconds", type=float, help="Stop a local check after this many seconds.")
    return p


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "profiles":
            for key, profile in profile_catalog()["profiles"].items():
                if profile.get("listing_group") == "installation-check" and not args.include_install_check:
                    continue
                print(f"{key:40s} {profile['title']}")
            file = ROOT / "reproduction_examples.json"
            if file.exists():
                print("\nResult comparisons (reproduce --example NAME):")
                for key, example in read_json(file).get("examples", {}).items():
                    print(f"{key:40s} {example['title']}")
            return 0
        if args.command == "reproduce":
            from .reproduction import main as reproduce
            return reproduce(args)
        if args.command == "analyse-paper":
            from .paper_analysis import main as analyse_paper
            return analyse_paper(args)
        if args.command == "monte-carlo":
            from .monte_carlo import main as monte_carlo
            return monte_carlo(args)
        if args.command == "dashboard-map":
            from .dashboard_map import main as dashboard_map
            return dashboard_map(args)
        if args.command == "record-results":
            from .recording import project
            report = project(Path(args.run_directory), Path(args.output), Path(args.station_table))
            print(json.dumps({"recording_policy": report["recording_policy"], "output": str(Path(args.output).resolve()),
                              "stranding": report["stranding"], "episodes": report["episode_count"],
                              "utilisation": report["utilisation"], "raw_trajectory_files_unchanged": True}, indent=2))
            return 0
        if args.command == "measure-service":
            from .result_metrics.simulator_service import measure_pair
            groups = {}
            for value in args.group:
                if "=" not in value:
                    raise ValueError("A reporting group must be NAME=ID,ID.")
                name, members = value.split("=", 1)
                if not name or name.isdigit() or name in groups:
                    raise ValueError("Reporting groups need distinct nonnumeric names.")
                ids = [int(x) for x in members.split(",")]
                if not ids or len(ids) != len(set(ids)) or any(x <= 0 for x in ids):
                    raise ValueError("Group members must be distinct positive area identifiers.")
                groups[name] = ids
            normal, outage = Path(args.normal_run).resolve(), Path(args.outage_run).resolve()
            report = measure_pair(normal, outage, Path(args.normal_records).resolve() if args.normal_records else normal / "derived_results",
                                  Path(args.outage_records).resolve() if args.outage_records else outage / "derived_results",
                                  Path(args.output).resolve(), args.grid, groups)
            print(json.dumps(report, indent=2))
            return 0
        if args.command == "replay-grid":
            run, runtime, output = (Path(value).expanduser().resolve() for value in
                                     (args.run_directory, args.runtime_directory, args.output))
            if not (runtime / "src/evcn").is_dir():
                raise ValueError("--runtime-directory must name the isolated runtime prepared for a matching case.")
            if output == run or output.is_relative_to(run) or run.is_relative_to(output):
                raise ValueError("Keep electrical replay output separate from the original run.")
            mode = "orig" if args.mode == "recorded" else "p1"
            env = os.environ.copy()
            env.update(PYTHONDONTWRITEBYTECODE="1", MPLCONFIGDIR=str(output / "cache/matplotlib"), NUMBA_CACHE_DIR=str(output / "cache/numba"))
            command = [sys.executable, "-B", str(Path(__file__).resolve().parent / "grid_replay_worker.py"),
                       str(run), str(runtime), mode, str(output)]
            return subprocess.run(command, cwd=runtime, env=env, timeout=args.max_seconds, check=False).returncode
        if args.command == "inspect-network":
            from .network_inputs import inspect
            report = inspect(Path(args.network_directory), Path(args.population) if args.population else None)
            print(json.dumps(report, indent=2))
            return 0 if not report["errors"] else 2
        if args.command == "methods":
            print((ROOT / "docs" / "MODEL_OPTIONS.md").read_text(encoding="utf-8"))
            return 0
        if args.command == "verify":
            print(json.dumps(verify_all_setups(), indent=2))
            return 0
        profile, cfg, source = select(args)
        if args.command == "show":
            view = {"profile": {k: v for k, v in profile.items() if k != "implementation"}}
            if args.raw:
                view["configuration"] = cfg
            else:
                sim, outage = cfg.get("simulation", {}), cfg.get("outage", {})
                view["settings"] = {"seed": cfg.get("seed"), "drivers": cfg.get("population_sample_size"),
                                    "simulation_days": sim.get("num_days"), "warmup_days": sim.get("warmup_days"),
                                    "time_step_minutes": sim.get("time_step_minutes"), "outage": outage,
                                    "grid_controls": {k: cfg.get("grid_reactive", {}).get(k) for k in ["relay_trip_enabled", "load_shedding_enabled"]}}
                view["note"] = "Use --raw only to inspect the underlying compatibility configuration; internal field names are preserved for reproducibility."
            print(json.dumps(view, indent=2))
            return 0
        if args.command == "check":
            report = inspect_inputs(profile, cfg, InputLayout(args, profile))
            if profile["implementation"] == "chronological_city_energy_reference":
                from .normal_energy_inputs import check_inputs
                report["normal_energy_reference_inputs"] = check_inputs(args, profile, cfg)
            print(json.dumps(report, indent=2))
            return 0
        runtime = prepare_workspace(args, profile, cfg, source)
        print(f"Prepared {runtime.parent}", flush=True)
        return 0 if args.command == "prepare" else execute(args, runtime)
    except (ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"EVCN-Simulator: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
