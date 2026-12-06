"""Apply the original daily-energy producer to its exact retained native run."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .normal_energy_reference import (
    RESOURCE_ROOT, _dump, _separate_output, calculate, check_reference, sha256,
)


def main(args, example, mapping, map_path):
    output = Path(args.output).expanduser().resolve()
    _separate_output(output)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty native-calculation output.")
    run = Path(mapping["run_directory"]).expanduser()
    if not run.is_absolute():
        run = Path(map_path).parent / run
    run = run.resolve()
    if not run.is_dir():
        raise ValueError("The native map must name an existing recorded run directory.")
    if output == run or output.is_relative_to(run) or run.is_relative_to(output):
        raise ValueError("Keep native-calculation outputs separate from the original run directory.")
    manifest = json.loads((RESOURCE_ROOT / "native_calculation_manifest.json").read_text(encoding="utf-8"))
    original = RESOURCE_ROOT / "original" / "compile_official_results.py"
    portable = Path(__file__).parent / "original_calculators" / "normal_energy_daily.py"
    if sha256(original) != manifest["original_compiler_sha256"] or sha256(portable) != manifest["portable_calculator_sha256"]:
        raise ValueError("The original daily-calculator source identity does not match.")
    inputs, before = {}, {}
    for name, expected in manifest["inputs"].items():
        source = run / name
        if not source.is_file() or source.is_symlink():
            raise ValueError("The recorded native stage needs the original independent file " + name)
        stat = source.stat()
        before[name] = (stat.st_size, stat.st_mtime_ns)
        digest = sha256(source)
        if digest != expected["sha256"]:
            raise ValueError("Recorded native input hash mismatch: " + name)
        inputs[name] = {"sha256": digest, "bytes": stat.st_size,
                        "role": expected["calculation_role"]}
    output.mkdir(parents=True, exist_ok=True)
    receipt = {
        "input_stage": "Original recorded native charging events, before daily aggregation",
        "inputs": inputs, "source_archive": manifest["source_archive"],
        "original_compiler_sha256": manifest["original_compiler_sha256"],
        "portable_calculator_sha256": manifest["portable_calculator_sha256"],
        "source_functions": ["rd", "daily"], "fresh_fleet_runs": 0,
        "scope": "Exact retained future-normal native run to original daily CSV and seven-day summary; not a fresh physical run.",
        "final_four_run_launcher_aliases": "Not reconstructed or claimed.",
    }
    if args.prepare_only:
        receipt["status"] = "PASS_NATIVE_INPUT_PREFLIGHT_ONLY"
        receipt["daily_calculation_performed"] = False
        receipt["large_inputs_copied"] = False
        _dump(output / "execution_receipt.json", receipt)
        print("Checked the original native input stage; no daily calculation or fleet run.")
        return 0
    from .original_calculators.normal_energy_daily import daily
    frame = daily(run, manifest["run_label"])
    derived = output / "native_daily_energy.csv"
    # Preserve the original compiler's concat/to_csv stage. Its decimal text is
    # reread by calculate(), exactly as the figure-stage observation path does.
    pd.concat([frame]).to_csv(derived, index=False)
    for name in inputs:
        stat = (run / name).stat()
        if (stat.st_size, stat.st_mtime_ns) != before[name]:
            raise ValueError("A native input changed during calculation: " + name)
    result = calculate(derived)
    # Neither expected row bytes nor expected statistics enter the calculation.
    expected = json.loads((RESOURCE_ROOT / "native_reference_assertions.json").read_text(encoding="utf-8"))
    derived_digest = sha256(derived)
    if derived_digest != expected["selected_nine_rows_csv_sha256"]:
        raise ValueError("The calculated nine-row native daily CSV differs from the separately stored original-row assertion.")
    assertions = check_reference(result, RESOURCE_ROOT / "reference_assertions.json")
    assertions["original_nine_row_csv_bytes_exact"] = True
    assertions["selected_csv_sha256"] = derived_digest
    _dump(output / "normal_energy_reference.json", result)
    pd.DataFrame(result["days"]).to_csv(output / "analysed_daily_energy.csv", index=False)
    _dump(output / "reference_check.json", assertions)
    receipt.update(status="PASS", daily_calculation_performed=True,
                   native_daily_rows=len(frame), original_csv_serialization_reparse=True,
                   derived_csv_sha256=derived_digest, assertions_after_calculation=True,
                   environment={"pandas": pd.__version__})
    _dump(output / "execution_receipt.json", receipt)
    print("Native normal-energy calculation: " + repr(result["mean_mwh_per_day"]) +
          " MWh/day; all nine serialized rows and seven-day reference checks match exactly.")
    return 0
