"""Run or measure a small, explicitly identified result comparison.

Each example fixes its source selection, configurations, input identities and
analysis. This runner has no campaign-generation or recalibration behaviour.
"""
from __future__ import annotations

from argparse import Namespace
import importlib
import json
import math
from pathlib import Path

from .network_rebuild import accept_built_network


ROOT = Path(__file__).resolve().parent / "resources"


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _resource(relative: str) -> Path:
    """Resolve a packaged resource without permitting an escape from its root."""
    path = (ROOT / relative).resolve()
    if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
        raise ValueError(f"Missing or invalid example resource: {relative}")
    return path


def _settings_identity(configuration: dict) -> dict:
    """Compare configured model settings, excluding output and descriptive records.

    Seeds, behaviour, charging policies and grid settings are all scientific
    settings. A matching horizon and outage alone cannot identify a run.
    """
    def settings(value):
        if isinstance(value, dict):
            return {key: settings(item) for key, item in value.items()
                    if not (key.startswith("_") and "doc" in key)}
        if isinstance(value, list):
            return [settings(item) for item in value]
        return value
    excluded = {"results_dir", "output_dir", "metadata", "audit"}
    return settings({key: value for key, value in configuration.items() if key not in excluded})


def _check_result_identity(directory: Path, configuration: dict) -> None:
    """Refuse an unrelated result directory instead of assigning it a case label."""
    snapshot = directory / "config_snapshot.json"
    if not snapshot.is_file():
        raise ValueError(f"Result directory has no config_snapshot.json: {directory}")
    found, expected = _settings_identity(_read(snapshot)), _settings_identity(configuration)
    if found != expected:
        differing = sorted(key for key in set(found) | set(expected) if found.get(key) != expected.get(key))
        raise ValueError(f"Result settings do not match the selected example: {directory}; differing fields: {differing}")


def _selected_result_directory(results_root: Path, configuration: dict) -> Path:
    """Locate this run's recorded layout without guessing from directory contents."""
    results_root = results_root.resolve()
    if (results_root / "config_snapshot.json").is_file():
        return results_root
    scenario_id = configuration.get("scenario_id")
    if not isinstance(scenario_id, str) or not scenario_id or scenario_id in {".", ".."} or Path(scenario_id).name != scenario_id:
        raise ValueError("The selected configuration has no safe, single-directory scenario identifier.")
    selected = (results_root / scenario_id).resolve()
    if selected.parent != results_root:
        raise ValueError("The selected result directory escapes its run's results directory.")
    if not (selected / "config_snapshot.json").is_file():
        raise ValueError(f"No result snapshot in the direct or configured scenario layout: {results_root}")
    return selected


def _expectations(metrics: dict, expected: dict) -> dict:
    """Compare selected numerical results using explicit absolute tolerances."""
    checks = {}
    for key, target in expected.items():
        if key not in metrics:
            raise ValueError(f"The analysis did not return expected metric {key}")
        actual, reference = metrics[key], target["value"]
        tolerance = float(target.get("absolute_tolerance", 0.0))
        if isinstance(reference, (int, float)) and not isinstance(reference, bool):
            passed = isinstance(actual, (int, float)) and math.isfinite(actual) and abs(actual - reference) <= tolerance
        else:
            passed = actual == reference
        checks[key] = {"value": actual, "reference": reference, "absolute_tolerance": tolerance,
                       "unit": target.get("unit"), "matches": bool(passed)}
    return checks


def main(args) -> int:
    from .cli import select, prepare_workspace, execute, sha256
    from .input_layout import InputLayout

    examples = _read(ROOT / "reproduction_examples.json")["examples"]
    if args.list:
        for key, example in examples.items():
            print(f"{key:36s} {example['title']}")
        return 0
    if args.example not in examples:
        raise ValueError("Unknown result example. Use reproduce --list.")
    example = examples[args.example]
    if example.get("kind") == "berlin-w20-energy":
        from .result_metrics.berlin_w20_energy import main as current_energy
        return current_energy(args, example)
    if example.get("kind") == "normal-energy-reference":
        from .result_metrics.normal_energy_reference import main as energy_reference
        return energy_reference(args, example)
    if example.get("kind") == "simulator-reported-mean":
        from .result_metrics.simulator_reported_mean import main as reported_mean
        return reported_mean(args, example)
    if example.get("kind") == "berlin-reported-mean":
        from .result_metrics.berlin_reported_execution import main as berlin_mean
        return berlin_mean(args, example)
    if example.get("kind") == "simulator-recorded-measurement":
        from .result_metrics.recorded_measurement_stage import main as recorded_measurement
        source_example = examples.get(example.get("source_example"))
        if not source_example:
            raise ValueError("The recorded-measurement route has no matching source example.")
        return recorded_measurement(args, example, source_example)
    if example.get("kind") == "operational-reported-execution":
        from .result_metrics.operational_reported_execution import main as operational_execution
        return operational_execution(args, example)
    if example.get("kind") == "operational-complete-means":
        from .result_metrics.operational_complete_means import main as complete_means
        return complete_means(args, example)
    if example.get("kind") == "operational-reported-mean":
        from .result_metrics.operational_reported_mean import main as operational_mean
        return operational_mean(args, example)
    if getattr(args, "write_results_map_template", None):
        raise ValueError("This mapping template is provided for selected Simulator reported-mean comparisons.")
    if not args.output:
        raise ValueError("Supply a new --output directory for this comparison.")
    if args.prepare_only and args.results_map:
        raise ValueError("Choose --prepare-only or --results-map, not both.")
    output = Path(args.output).expanduser().resolve()
    if output.is_relative_to(ROOT.parent.parent) or ROOT.parent.parent.is_relative_to(output):
        raise ValueError("Keep comparison outputs outside the software directory.")
    supplied = _read(Path(args.results_map).expanduser().resolve()) if args.results_map else None
    expected_ids = {run["id"] for run in example["runs"]}
    if supplied is not None and (not isinstance(supplied, dict) or set(supplied) != expected_ids):
        raise ValueError(f"The results map must contain exactly these run IDs: {sorted(expected_ids)}")
    for value in list((supplied or {}).values()) + [v for v in (args.dataset_root, args.data_root, args.shared_dataset_root) if v]:
        root = Path(value).expanduser().resolve()
        if output == root or output.is_relative_to(root) or root.is_relative_to(output):
            raise ValueError("Keep comparison outputs separate from supplied datasets and results.")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Refusing to overwrite a nonempty comparison directory: {output}")

    # Validate every selected configuration/input before preparing any run.
    plans = []
    for run in example["runs"]:
        source = _resource(run["configuration"])
        if sha256(source) != run["configuration_sha256"]:
            raise ValueError(f"Example configuration failed its hash check: {run['id']}")
        command = Namespace(command="run", configuration=str(source), execution_setup=run["execution_setup"],
                            method=None, profile=None, override=None, model_options=None, seed=None, sample=None,
                            days=None, warmup_days=None, dataset_root=args.dataset_root, data_root=args.data_root,
                            shared_dataset_root=args.shared_dataset_root, output=str(output / "runs" / run["id"]),
                            max_seconds=args.max_seconds)
        profile, configuration, _ = select(command)
        profile.update(id=run["id"], title=run["title"],
                       reproduction_status="Selected result example; numerical correspondence is checked after analysis.")
        if supplied is not None:
            directory = Path(supplied[run["id"]]).expanduser().resolve()
            _check_result_identity(directory, configuration)
        else:
            layout = InputLayout(command, profile)
            for entry in run.get("expected_inputs", []):
                resolved = layout.resolve(entry["engine_path"])
                if not resolved or not resolved[0].is_file() or sha256(resolved[0]) != entry["sha256"]:
                    if accept_built_network(entry, layout, command, profile, configuration):
                        continue
                    raise ValueError(f"{run['id']}: required input identity does not match {entry['engine_path']}")
        plans.append((run, command, profile, configuration, source))
    output.mkdir(parents=True, exist_ok=True)
    (output / "comparison_definition.json").write_text(json.dumps(example, indent=2) + "\n")
    paths, records = {}, []
    for run, command, profile, configuration, source in plans:
        if supplied is not None:
            paths[run["id"]] = Path(supplied[run["id"]]).expanduser().resolve()
            records.append({"run": run["id"], "action": "read existing results"})
            continue
        runtime = prepare_workspace(command, profile, configuration, source)
        if args.prepare_only:
            records.append({"run": run["id"], "action": "prepared; no simulation"})
            continue
        code = execute(command, runtime)
        records.append({"run": run["id"], "returncode": code})
        if code:
            (output / "comparison_status.json").write_text(json.dumps({"status": "simulation did not complete", "runs": records}, indent=2) + "\n")
            return code
        paths[run["id"]] = _selected_result_directory(output / "runs" / run["id"] / "results", configuration)
        _check_result_identity(paths[run["id"]], configuration)
    if args.prepare_only:
        (output / "comparison_status.json").write_text(json.dumps({"status": "prepared; no numerical reproduction claimed", "runs": records}, indent=2) + "\n")
        print(f"Prepared {len(records)} runs without simulating: {output}")
        return 0
    module = importlib.import_module(".result_metrics." + example["measurement_module"], package=__package__)
    metrics = getattr(module, example.get("measurement_function", "measure"))(paths)
    checks = _expectations(metrics, example["expected_metrics"])
    passed = all(item["matches"] for item in checks.values())
    report = {"example": args.example, "title": example["title"], "reference_scope": example["reference_scope"],
              "action": "measurement of supplied results" if supplied is not None else "new simulations and measurement",
              "checks": checks, "all_selected_metrics_match": passed, "runs": records,
              "scope": "Only the identified comparison; not a complete-paper or empirical-validation claim."}
    (output / "comparison_report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if passed else 1
