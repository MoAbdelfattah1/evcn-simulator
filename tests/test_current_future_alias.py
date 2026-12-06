"""Protect the natural current-future command from selecting the legacy record."""
from argparse import Namespace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from evcn_release import reproduction
from evcn_release.result_metrics import berlin_w20_energy as current
from evcn_release.result_metrics import normal_energy_reference as legacy

class CurrentFutureAliasTests(unittest.TestCase):
    def invoke(self, name, output):
        args = Namespace(list=False, example=name, output=str(output), results_map=None,
                         prepare_only=False, write_results_map_template=None,
                         dataset_root=None, data_root=None, shared_dataset_root=None,
                         recorded_measurement_root=None, check_recorded_reference=False,
                         max_seconds=None)
        self.assertEqual(reproduction.main(args), 0)

    def test_natural_name_calculates_current_seventy_days(self):
        with tempfile.TemporaryDirectory(prefix="current_alias_") as tmp:
            out = Path(tmp) / "output"
            with patch.object(legacy, "main", side_effect=AssertionError("Natural name must not select legacy")):
                self.invoke("berlin-future-normal-energy", out)
            result = json.loads((out / "berlin_2030_normal_energy.json").read_text())
            self.assertEqual(result["display_mean_mwh_per_day"], "870")
            self.assertEqual(len(result["days"]), 70)

    def test_alias_and_canonical_scientific_outputs_agree(self):
        with tempfile.TemporaryDirectory(prefix="current_alias_pair_") as tmp:
            root = Path(tmp)
            self.invoke("berlin-future-normal-energy", root / "alias")
            self.invoke("berlin-2030-normal-energy", root / "canonical")
            for name in ["berlin_2030_normal_energy.json", "analysed_daily_energy.csv", "reference_check.json"]:
                self.assertEqual((root / "alias" / name).read_bytes(), (root / "canonical" / name).read_bytes())

    def test_explicit_legacy_command_remains_separate(self):
        catalogue = json.loads((reproduction.ROOT / "reproduction_examples.json").read_text())["examples"]
        self.assertEqual(catalogue["berlin-legacy-future-normal-energy"]["kind"], "normal-energy-reference")
        result = legacy.calculate(legacy.RESOURCE_ROOT / "OFFICIAL_DAILY_ENERGY.csv")
        self.assertEqual(result["display_mean_mwh_per_day"], "785")
        self.assertTrue(legacy.check_reference(result, legacy.RESOURCE_ROOT / "reference_assertions.json")["all_exact"])

if __name__ == "__main__":
    unittest.main()
