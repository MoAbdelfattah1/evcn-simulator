"""Recalculate a normal-operation energy reference from recorded daily energy.

The original comparison reads daily home, workplace and public charging energy.
This command preserves that calculation stage; it does not run a vehicle fleet.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

from .normal_energy_summary import STATISTICS, summarise_locations

RESOURCE_ROOT = Path(__file__).resolve().parents[1] / "resources" / "normal_energy_reference"
DAYS = [3, 4, 5, 6, 7, 8, 9]
RUN_LABEL = "Berlin 2030 normal"


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def calculate(observations):
    """Apply the original daily selection, layer order and pandas reductions."""
    t = pd.read_csv(observations)
    columns = {"day", "energy_home_MWh", "energy_public_MWh", "energy_work_MWh", "run"}
    if not columns.issubset(t.columns):
        raise ValueError("The daily-energy stage requires day, run and all three charging-location energy columns.")
    t["total"] = t.energy_home_MWh + t.energy_public_MWh + t.energy_work_MWh
    t = t[t.day.isin(DAYS) & t.run.str.contains("normal")]
    f30 = t[t.run == RUN_LABEL].set_index("day")
    if list(f30.index) != DAYS or f30.index.duplicated().any():
        raise ValueError("The reference requires one recorded normal-operation row for each analysed day 3–9, in original order.")
    f30 = pd.DataFrame({"home": f30.energy_home_MWh,
                        "work": f30.energy_work_MWh,
                        "public": f30.energy_public_MWh})
    if not np.isfinite(f30.to_numpy(dtype=float)).all() or (f30 < 0).any().any():
        raise ValueError("Recorded daily charging energy must be finite and nonnegative.")
    t30, summary = summarise_locations(f30)
    result = {key: summary[key] for key in STATISTICS}
    result["display_mean_mwh_per_day"] = summary["display_mean_mwh_per_day"]
    result["analysed_days"] = DAYS
    result["run_label"] = RUN_LABEL
    result["days"] = [{"day": int(day), "home_mwh": float(f30.loc[day, "home"]),
                       "work_mwh": float(f30.loc[day, "work"]),
                       "public_mwh": float(f30.loc[day, "public"]),
                       "total_mwh": float(t30.loc[day])} for day in DAYS]
    return result


def check_reference(result, assertions_path):
    """Compare results only after the original calculation has finished."""
    expected = json.loads(Path(assertions_path).read_text(encoding="utf-8"))
    checks = {key: float(result[key]).hex() == float(expected[key]).hex()
              for key in ["mean_mwh_per_day", "minimum_mwh_per_day", "maximum_mwh_per_day"]}
    checks["display_mean_mwh_per_day"] = result["display_mean_mwh_per_day"] == expected["display_mean_mwh_per_day"]
    checks["all_seven_daily_totals"] = all(
        float(row["total_mwh"]).hex() == float(expected["daily_total_mwh"][str(row["day"])]).hex()
        for row in result["days"])
    if not all(checks.values()):
        raise ValueError("The calculated normal-energy reference differs from the separately stored reference assertions: " + str(checks))
    return {"all_exact": True, "checks": checks, "comparison": "binary64 exact, after calculation"}


def _dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _separate_output(path):
    software = Path(__file__).resolve().parents[2]
    if path == software or path.is_relative_to(software) or software.is_relative_to(path):
        raise ValueError("Keep comparison outputs and templates outside the software directory.")


def main(args, example):
    if args.write_results_map_template:
        target = Path(args.write_results_map_template).expanduser().resolve()
        _separate_output(target)
        if target.exists():
            raise ValueError("Choose a new results-map filename outside the installed package.")
        target.parent.mkdir(parents=True, exist_ok=True)
        _dump(target, {
            "stage": "recorded-daily-charging-energy",
            "observations_csv": "path/to/OFFICIAL_DAILY_ENERGY.csv",
            "note": "Supply the exact recorded daily-energy observations, not final means or a different fleet run."})
        print("Wrote the normal-energy observation map template.")
        return 0
    if not args.output:
        raise ValueError("--output is required; choose a new directory.")
    output = Path(args.output).expanduser().resolve()
    _separate_output(output)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to overwrite a nonempty output directory.")
    if output == RESOURCE_ROOT or output.is_relative_to(RESOURCE_ROOT) or RESOURCE_ROOT.is_relative_to(output):
        raise ValueError("Keep output separate from the packaged reference observations.")
    observations = RESOURCE_ROOT / "OFFICIAL_DAILY_ENERGY.csv"
    if args.results_map:
        mapping = Path(args.results_map).expanduser().resolve()
        supplied = json.loads(mapping.read_text(encoding="utf-8"))
        if supplied.get("stage") == "native-normal-charging-energy":
            from .normal_energy_native import main as native_energy
            return native_energy(args, example, supplied, mapping)
        if supplied.get("stage") != "recorded-daily-charging-energy":
            raise ValueError("This command consumes the recorded daily-energy stage, not a raw-run or final-mean map.")
        observations = Path(supplied["observations_csv"]).expanduser()
        if not observations.is_absolute():
            observations = mapping.parent / observations
        observations = observations.resolve()
    manifest = json.loads((RESOURCE_ROOT / "calculation_manifest.json").read_text(encoding="utf-8"))
    digest = sha256(observations)
    if digest != manifest["observations_sha256"]:
        raise ValueError("The supplied observations are not the exact recorded daily-energy source for this reference.")
    if output == observations.parent or observations.is_relative_to(output):
        raise ValueError("The output must not contain or overwrite its observation source.")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(observations, output / "recorded_daily_energy.csv")
    receipt = {"input_stage": "recorded daily charging energy, before selection and summary",
               "observation_sha256": digest, "original_observation_rows": 36,
               "vehicles": 168595, "vehicle_model_labels": 12, "seed": 42,
               "simulation_days": 9, "warmup_days": 2,
               "fresh_fleet_runs": 0,
               "scope": "Original recorded observations to the normal-energy comparison; not a fresh physical-run verification.",
               "calculation_provenance": manifest["original_expressions"]}
    if args.prepare_only:
        receipt["status"] = "prepared-recorded-observations"
        _dump(output / "execution_receipt.json", receipt)
        print("Prepared the exact daily-energy observation stage; no fleet was run.")
        return 0
    result = calculate(observations)
    # Expected statistics are opened only after the original calculation.
    assertions = check_reference(result, RESOURCE_ROOT / "reference_assertions.json")
    _dump(output / "normal_energy_reference.json", result)
    pd.DataFrame(result["days"]).to_csv(output / "analysed_daily_energy.csv", index=False)
    _dump(output / "reference_check.json", assertions)
    receipt.update(status="PASS", assertions_after_calculation=True,
                   environment={"pandas": pd.__version__, "numpy": np.__version__})
    _dump(output / "execution_receipt.json", receipt)
    print("Normal-energy reference: " + repr(result["mean_mwh_per_day"]) +
          " MWh/day; mean, minimum, maximum and all seven daily totals match exactly.")
    return 0
