"""Regression and rejection checks for the two distinct recorded-energy routes."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from argparse import Namespace
from unittest.mock import patch
from evcn_release.result_metrics import berlin_w20_energy as current
from evcn_release.result_metrics import normal_energy_reference as legacy


class RecordedEnergyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="evcn_energy_test_")
        self.root = Path(self.temp.name)
        self.source = current.RESOURCE_ROOT / "recorded_daily_energy.csv"
        self.calculated = current.calculate(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def changed_csv(self, transform):
        with self.source.open(newline="") as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        transform(rows)
        target = self.root / "changed.csv"
        with target.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return target

    def test_stored_current_bar_and_all_run_days(self):
        checks = current.check_reference(self.calculated, current.RESOURCE_ROOT / "reference_assertions.json")
        self.assertTrue(checks["all_exact"])
        self.assertEqual(len(self.calculated["days"]), 70)
        self.assertEqual({(r["seed"], r["day"]) for r in self.calculated["days"]},
                         {(s, d) for s in current.SEEDS for d in current.DAYS})

    def test_trace_column_is_not_the_plotted_energy(self):
        path = self.changed_csv(lambda rows: [r.update(trace_total_mwh="9999999") for r in rows])
        self.assertEqual(current.calculate(path), self.calculated)

    def test_renderer_rebuilds_total_from_locations(self):
        path = self.changed_csv(lambda rows: [r.update(total_mwh="9999999") for r in rows])
        self.assertEqual(current.calculate(path), self.calculated)

    def test_missing_selected_day_rejected(self):
        path = self.changed_csv(lambda rows: rows.pop(0))
        with self.assertRaises(ValueError): current.calculate(path)

    def test_duplicate_selected_day_rejected(self):
        path = self.changed_csv(lambda rows: rows.append(dict(rows[0])))
        with self.assertRaises(ValueError): current.calculate(path)

    def test_wrong_seed_rejected(self):
        path = self.changed_csv(lambda rows: [r.update(seed="900043") for r in rows if r["seed"] == "900042"])
        with self.assertRaises(ValueError): current.calculate(path)

    def test_wrong_cohort_rejected(self):
        path = self.changed_csv(lambda rows: rows[0].update(agents="3500"))
        with self.assertRaises(ValueError): current.calculate(path)

    def test_wrong_window_rejected(self):
        path = self.changed_csv(lambda rows: rows[0].update(simulation_day="10"))
        with self.assertRaises(ValueError): current.calculate(path)

    def test_nonfinite_and_negative_energy_rejected(self):
        for value in ["NaN", "-1"]:
            path = self.changed_csv(lambda rows: rows[0].update(home_mwh=value))
            with self.assertRaises(ValueError): current.calculate(path)

    def test_comparison_bands_are_not_rescaled(self):
        result = current.compare_bounds(self.calculated, current.RESOURCE_ROOT / "comparison_bounds.json")
        self.assertFalse(result["additional_fleet_scaling"])
        self.assertEqual(result["comparisons"]["rli"], dict(lower_mwh_per_day=540.0, upper_mwh_per_day=658.0, mean_position="above"))
        self.assertEqual(result["comparisons"]["straub"], dict(lower_mwh_per_day=882.0, upper_mwh_per_day=983.0, mean_position="below"))

    def test_altered_observation_identity_rejected_before_output(self):
        observations = self.changed_csv(lambda rows: rows[0].update(home_mwh="1"))
        mapping = self.root / "map.json"
        mapping.write_text(json.dumps(dict(stage=current.STAGE, observations_csv=str(observations))))
        out = self.root / "output"
        args = Namespace(write_results_map_template=None, output=str(out), results_map=str(mapping), prepare_only=False)
        with self.assertRaises(ValueError): current.main(args, {})
        self.assertFalse(out.exists())

    def test_relative_map_and_output_refusal(self):
        (self.root / "observations.csv").write_bytes(self.source.read_bytes())
        mapping = self.root / "map.json"
        mapping.write_text(json.dumps(dict(stage=current.STAGE, observations_csv="observations.csv")))
        args = Namespace(write_results_map_template=None, output=str(self.root / "output"), results_map=str(mapping), prepare_only=False)
        self.assertEqual(current.main(args, {}), 0)
        with self.assertRaises(ValueError): current.main(args, {})

    def test_prepare_does_not_calculate_or_claim_reproduction(self):
        args = Namespace(write_results_map_template=None, output=str(self.root / "prepared"), results_map=None, prepare_only=True)
        with patch.object(current, "calculate", side_effect=AssertionError("Preparation must not calculate")):
            self.assertEqual(current.main(args, {}), 0)
        receipt = json.loads((self.root / "prepared/execution_receipt.json").read_text())
        self.assertEqual(receipt["status"], "prepared-recorded-observations")
        self.assertEqual(receipt["fresh_fleet_runs"], 0)

    def test_legacy_reference_remains_separate_and_exact(self):
        result = legacy.calculate(legacy.RESOURCE_ROOT / "OFFICIAL_DAILY_ENERGY.csv")
        self.assertTrue(legacy.check_reference(result, legacy.RESOURCE_ROOT / "reference_assertions.json")["all_exact"])
        self.assertEqual(result["display_mean_mwh_per_day"], "785")
        self.assertEqual(self.calculated["display_mean_mwh_per_day"], "870")


if __name__ == "__main__":
    unittest.main()
