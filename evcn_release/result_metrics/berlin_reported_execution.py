"""Prepare or execute the exact Berlin ensemble, then use its original analysis.

This adapter selects saved inputs and preserved source configurations. Numerical
measurement remains in berlin_reported_mean; Berlin uses its recorded grid rows.
"""
from __future__ import annotations
from argparse import Namespace
import copy
import json
from pathlib import Path
import shutil
from .simulator_reported_mean import _check_configuration, _settings_sha
from ..recording import csv_path


def main(args, example):
    from ..cli import select, prepare_workspace, execute, sha256
    from ..input_layout import InputLayout
    from ..reproduction import _resource, _selected_result_directory
    from .berlin_reported_mean import main as analyse

    if getattr(args, "write_results_map_template", None):
        target = Path(args.write_results_map_template).expanduser().resolve()
        if target.exists():
            raise ValueError("Refusing to overwrite an existing results map.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_resource(example["results_map_template"]), target)
        print(f"Wrote forty-run Berlin results-map template: {target}")
        return 0
    if args.results_map:
        return analyse(args, example)
    if not any([args.dataset_root, args.data_root, args.shared_dataset_root]):
        raise ValueError("Supply an exact forty-run --results-map, or provide the complete Berlin and shared datasets to prepare or execute its saved configurations.")
    if not args.output:
        raise ValueError("Supply a new --output directory.")
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[2]
    if output == software or output.is_relative_to(software) or software.is_relative_to(output):
        raise ValueError("Keep run and analysis outputs outside the software directory.")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty ensemble directory.")
    plans, checked_inputs = [], {}
    for run in example["runs"]:
        source = _resource(run["configuration"])
        if sha256(source) != run["configuration_sha256"]:
            raise ValueError(f"Packaged configuration identity differs: {run['id']}")
        command = Namespace(command="run", configuration=str(source), execution_setup=run["execution_setup"],
                            method=None, profile=None, override=None, model_options=None, seed=None, sample=None,
                            days=None, warmup_days=None, recording_policy="station-attempts",
                            dataset_root=args.dataset_root, data_root=args.data_root, shared_dataset_root=args.shared_dataset_root,
                            output=str(output / "runs" / run["id"]), max_seconds=args.max_seconds)
        profile, configuration, _ = select(command)
        if _settings_sha(configuration) != run["expected_start_settings_sha256"]:
            raise ValueError(f"Effective configuration differs from the original Berlin execution: {run['id']}")
        profile.update(id=run["id"], title=run["title"])
        layout = InputLayout(command, profile)
        for item in run["expected_inputs"]:
            resolved = layout.resolve(item["engine_path"])
            if not resolved or not resolved[0].is_file():
                raise ValueError(f"Missing exact Berlin input: {item['engine_path']}")
            path = resolved[0].resolve()
            if path not in checked_inputs:
                checked_inputs[path] = sha256(path)
            if checked_inputs[path] != item["sha256"]:
                raise ValueError(f"Input identity differs: {item['engine_path']}")
        plans.append((run, command, profile, configuration, source))
    output.mkdir(parents=True, exist_ok=True)
    (output / "comparison_definition.json").write_text(json.dumps(example, indent=2) + "\n")
    results, actions = {}, []
    for run, command, profile, configuration, source in plans:
        runtime = prepare_workspace(command, profile, configuration, source)
        action = {"id": run["id"], "runtime": str(runtime), "status": "prepared; no vehicle or grid simulation"}
        if not args.prepare_only:
            code = execute(command, runtime)
            action.update(status="executed", returncode=code)
            if code:
                raise ValueError(f"Berlin run {run['id']} did not finish successfully: {code}")
            raw = _selected_result_directory(runtime.parent / "results", configuration)
            _check_configuration(raw, run)
            records = raw / "derived_results"
            results[run["id"]] = {"raw": str(raw), "records": str(records),
                                  "episodes": str(csv_path(records, "charging_episodes.csv"))}
        actions.append(action)
        (output / "execution_plan.json").write_text(json.dumps(actions, indent=2) + "\n")
    if args.prepare_only:
        report = {"status": "prepared exact forty-run Berlin ensemble; no numerical reproduction or fresh execution claimed", "run_count": len(actions), "seed_list": example["seed_list"], "checked_external_input_files": len(checked_inputs), "electrical_measurement": "original recorded Berlin grid rows; no isolated-area replay"}
        (output / "comparison_status.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        return 0
    mapping = output / "completed_results_map.json"
    mapping.write_text(json.dumps(results, indent=2) + "\n")
    analysis_args = copy.copy(args)
    analysis_args.results_map = str(mapping)
    analysis_args.output = str(output / "reported_mean_analysis")
    analysis_args.prepare_only = False
    code = analyse(analysis_args, example)
    (output / "comparison_status.json").write_text(json.dumps({"status": "completed ensemble and original result calculation", "analysis_returncode": code, "analysis_output": analysis_args.output, "run_count": len(actions)}, indent=2) + "\n")
    return code
