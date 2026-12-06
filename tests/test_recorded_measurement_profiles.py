"""Packaged route and identity-profile checks for the measured-stage adapter."""
import json
from pathlib import Path
import unittest


RESOURCE_ROOT = Path(__file__).resolve().parents[1] / "evcn_release" / "resources"


class RecordedMeasurementProfileTests(unittest.TestCase):
    def test_routes_are_distinct_from_native_and_bind_the_expected_profiles(self):
        examples = json.loads((RESOURCE_ROOT / "reproduction_examples.json").read_text())["examples"]
        expected = {
            "simulator-response-recorded-measurements": ("six_district_v1", "simulator-response-means"),
            "simulator-berlin-response-recorded-measurements": ("berlin_v1", "simulator-berlin-response-means"),
        }
        for name, (profile, source) in expected.items():
            route = examples[name]
            self.assertEqual(route["kind"], "simulator-recorded-measurement")
            self.assertEqual(route["measurement_profile"], profile)
            self.assertEqual(route["source_example"], source)

    def test_profiles_bind_only_the_closed_compact_stage_members(self):
        identities = json.loads((RESOURCE_ROOT / "recorded_measurement_stage" / "input_identity.json").read_text())
        six = identities["profiles"]["six_district_v1"]
        berlin = identities["profiles"]["berlin_v1"]
        self.assertEqual(six["case"], "six_district")
        self.assertEqual(berlin["case"], "berlin")
        self.assertEqual(len(six["scientific_inputs"]), 121)
        self.assertEqual(len(six["assertion_fixtures"]), 10)
        self.assertEqual(len(berlin["scientific_inputs"]), 81)
        self.assertEqual(len(berlin["assertion_fixtures"]), 85)
        self.assertIn("COMPACT_STAGE_DESCRIPTOR.json", six["scientific_inputs"])
        self.assertIn("COMPACT_STAGE_DESCRIPTOR.json", berlin["scientific_inputs"])


if __name__ == "__main__":
    unittest.main()
