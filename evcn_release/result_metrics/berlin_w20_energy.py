"""Reproduce the current paper's Berlin 2030 bar from its ten-run daily stage.

This reads the unchanged recorded CSV, selects the original seven days per run,
and repeats the plotted calculation. It never runs or changes a vehicle model.
"""
from __future__ import annotations
import json
from pathlib import Path
import platform
import shutil
import numpy as np
import pandas as pd
from .normal_energy_reference import _dump, _separate_output, sha256
from .normal_energy_summary import STATISTICS, summarise_locations

RESOURCE_ROOT = Path(__file__).resolve().parents[1] / "resources" / "berlin_w20_energy"
DAYS = list(range(3, 10))
SEEDS = [42 + 100000 * k for k in range(10)]
STAGE = "recorded-w20-berlin-daily-energy"


def calculate(observations):
    """Apply the original horizon/day selection and location sum to 70 run-days."""
    data = pd.read_csv(observations, dtype={"horizon": str})
    required = {"horizon", "seed", "simulation_day", "agents", "home_mwh", "work_mwh", "public_mwh"}
    if not required.issubset(data.columns):
        raise ValueError("The W20 daily stage requires horizon, seed, simulation_day, agents and all three location energies.")
    selected = data[(data.horizon == "2030") & data.simulation_day.isin(DAYS)].copy()
    if len(selected) != 70 or set(selected.seed) != set(SEEDS):
        raise ValueError("The current paper requires ten specified seeds and seven analysed days per seed.")
    if selected.duplicated(["seed", "simulation_day"]).any():
        raise ValueError("A seed/day observation appears more than once.")
    if not (selected.agents == 168595).all():
        raise ValueError("The selected future cohort must contain 168595 vehicles.")
    for seed in SEEDS:
        if selected.loc[selected.seed == seed, "simulation_day"].tolist() != DAYS:
            raise ValueError("Each seed must retain one original-order observation for every day 3–9.")
    locations = pd.DataFrame({"home": selected.home_mwh, "work": selected.work_mwh, "public": selected.public_mwh})
    totals, result = summarise_locations(locations)
    # The rendering stage rebuilds this sum from locations. Neither the separate
    # trace_total_mwh check column nor a final reported mean enters the arithmetic.
    result.update(horizon="2030", analysed_days=DAYS, seeds=SEEDS,
                  run_count=10, selected_run_days=70, original_csv_rows=len(data),
                  statistic="mean/minimum/maximum across 70 run-day location sums",
                  range_interpretation="daily run-day extrema; not a confidence interval or replication-mean range")
    result["days"] = [dict(seed=int(row.seed), day=int(row.simulation_day),
                           home_mwh=float(row.home_mwh), work_mwh=float(row.work_mwh),
                           public_mwh=float(row.public_mwh), total_mwh=float(totals.loc[index]))
                      for index, row in selected.iterrows()]
    return result


def compare_bounds(result, bounds_path):
    """Compare to the figure's already fleet-scaled bands without scaling again."""
    bounds = json.loads(Path(bounds_path).read_text(encoding="utf-8"))
    mean = result["mean_mwh_per_day"]
    comparisons = {}
    for name, values in bounds["2030"].items():
        lower, upper = map(float, values)
        if not 0 <= lower <= upper:
            raise ValueError("A comparison band has invalid ordered bounds.")
        relation = "below" if mean < lower else "above" if mean > upper else "within"
        comparisons[name] = dict(lower_mwh_per_day=lower, upper_mwh_per_day=upper, mean_position=relation)
    return dict(comparisons=comparisons, basis=bounds["basis"], additional_fleet_scaling=False)


def check_reference(result, assertions_path):
    """Read independent stored assertions only after calculating the observations."""
    expected = json.loads(Path(assertions_path).read_text(encoding="utf-8"))
    checks = {key: float(result[key]).hex() == float(expected[key]).hex() for key in STATISTICS}
    checks.update({"display_" + key: result["display_" + key] == expected["display_" + key] for key in STATISTICS})
    checks["selected_run_days"] = result["selected_run_days"] == expected["selected_run_days"]
    if not all(checks.values()):
        raise ValueError("Calculated W20 daily summary differs from its stored assertions: " + str(checks))
    return dict(all_exact=True, checks=checks, comparison="binary64 exact; assertions read after calculation")


def main(args, example):
    if args.write_results_map_template:
        target = Path(args.write_results_map_template).expanduser().resolve()
        _separate_output(target)
        if target.exists():
            raise ValueError("Choose a new results-map filename.")
        target.parent.mkdir(parents=True, exist_ok=True)
        _dump(target, dict(stage=STAGE, observations_csv="path/to/fig8_berlin_daily_energy_w20.csv",
                           note="Supply the unchanged 140-row daily-stage CSV; do not supply a final mean or the historical dev38 record."))
        return 0
    if not args.output:
        raise ValueError("--output is required; choose a new directory.")
    output = Path(args.output).expanduser().resolve()
    _separate_output(output)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Refusing to overwrite a nonempty output directory.")
    observations = RESOURCE_ROOT / "recorded_daily_energy.csv"
    if args.results_map:
        mapping = Path(args.results_map).expanduser().resolve()
        supplied = json.loads(mapping.read_text(encoding="utf-8"))
        if not isinstance(supplied, dict) or supplied.get("stage") != STAGE:
            raise ValueError("Use the W20 recorded daily-energy stage, not a raw-run, legacy or final-mean map.")
        observations = Path(supplied["observations_csv"]).expanduser()
        if not observations.is_absolute():
            observations = mapping.parent / observations
        observations = observations.resolve()
    manifest = json.loads((RESOURCE_ROOT / "calculation_manifest.json").read_text(encoding="utf-8"))
    digest = sha256(observations)
    if digest != manifest["observations_sha256"]:
        raise ValueError("The supplied observations do not match the exact current-paper W20 source CSV.")
    if observations.is_relative_to(output) or output == observations.parent:
        raise ValueError("Output must not contain or overwrite the observations.")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(observations, output / "recorded_daily_energy.csv")
    receipt = dict(input_stage=STAGE, observation_sha256=digest, original_rows=140,
                   run_count=10, selected_run_days=70, vehicles_per_run=168595,
                   vehicle_model_labels=14, simulated_days_per_run=14, warmup_days=2,
                   fresh_fleet_runs=0, source_bindings=manifest,
                   scope="Recorded daily-stage calculation for current Figure 8; no native-output reaggregation or fresh-fleet verification.")
    if args.prepare_only:
        receipt["status"] = "prepared-recorded-observations"
        _dump(output / "execution_receipt.json", receipt)
        return 0
    result = calculate(observations)
    result.update(compare_bounds(result, RESOURCE_ROOT / "comparison_bounds.json"))
    assertions = check_reference(result, RESOURCE_ROOT / "reference_assertions.json")
    _dump(output / "berlin_2030_normal_energy.json", result)
    pd.DataFrame(result["days"]).to_csv(output / "analysed_daily_energy.csv", index=False)
    _dump(output / "reference_check.json", assertions)
    receipt.update(status="PASS", assertions_after_calculation=True,
                   environment=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__))
    _dump(output / "execution_receipt.json", receipt)
    print("Current Berlin 2030 energy: " + result["display_mean_mwh_per_day"] +
          " MWh/day (daily range " + result["display_minimum_mwh_per_day"] + "–" +
          result["display_maximum_mwh_per_day"] + "); ten recorded runs, no simulation.")
    return 0
