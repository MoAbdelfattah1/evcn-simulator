import copy
import json
import math
from pathlib import Path
import unittest

from evcn_release import network_rebuild as N
from evcn_release.result_metrics.simulator_reported_mean import _settings_sha


class SettingsIdentityTests(unittest.TestCase):
    def test_top_level_notes_and_run_label_do_not_count(self):
        base = {"mode": "a_14d", "scenario_notes": {"note": "x"}, "simulation": {"num_days": 14}, "power": {"mode": "ac"}}
        self.assertEqual(_settings_sha(base), _settings_sha(dict(base, mode="b_14d", scenario_notes={"note": "y"})))

    def test_real_settings_still_count(self):
        base = {"mode": "a_14d", "simulation": {"num_days": 14}, "power": {"mode": "ac"}}
        self.assertNotEqual(_settings_sha(base), _settings_sha(dict(base, simulation={"num_days": 15})))
        self.assertNotEqual(_settings_sha(base), _settings_sha(dict(base, power={"mode": "dc"})))


class NetworkReferenceTests(unittest.TestCase):
    def test_reference_holds_no_coordinates(self):
        ref = json.loads(N.REFERENCE.read_text())
        coords = ref["coordinates"]
        self.assertEqual(coords["count"], len(coords["residues"]))
        self.assertTrue(all(abs(r) <= coords["tolerance"] for r in coords["residues"]))
        self.assertEqual(set(ref["exact_files"]), {"district_links.csv", "all_pairs_shortest_paths.csv"})

    def test_coordinate_cells_accept_small_and_reject_large_differences(self):
        width = 2e-12
        values = [0.0123456789012345, -0.0987654321098765, 0.0435688294922478]
        residues = [v - (math.floor(v / width) + 0.5) * width for v in values]
        digest = N.coordinate_cells(values, residues, width)
        self.assertEqual(N.coordinate_cells([v + 3e-16 for v in values], residues, width), digest)
        self.assertEqual(N.coordinate_cells([values[0] + 9e-13] + values[1:], residues, width), digest)
        self.assertNotEqual(N.coordinate_cells([values[0] + 1e-9] + values[1:], residues, width), digest)
        self.assertNotEqual(N.coordinate_cells([values[0] + 1.2e-12] + values[1:], residues, width), digest)


class HistoricalStateLabelTests(unittest.TestCase):
    def _configuration(self):
        path = Path(N.ROOT) / "resources/operational_reported_execution/configurations/s42-d4d6-c100-on.json"
        return json.loads(path.read_text())

    def test_labels_do_not_count_but_real_settings_do(self):
        from evcn_release.execution_guards import prepare_execution_configuration
        base = self._configuration()
        accepted = prepare_execution_configuration(copy.deepcopy(base), "daily_activity_controls_historical")
        self.assertIsNone(accepted["shed_schedule_source"])
        relabelled = dict(copy.deepcopy(base), scenario_id="another_name", mode="another_name_9d", location_key="another_name")
        prepare_execution_configuration(relabelled, "daily_activity_controls_historical")
        changed = copy.deepcopy(base)
        changed["simulation"]["num_days"] = int(changed["simulation"]["num_days"]) + 1
        with self.assertRaises(ValueError):
            prepare_execution_configuration(changed, "daily_activity_controls_historical")


if __name__ == "__main__":
    unittest.main()
