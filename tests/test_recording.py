"""Observation-policy regressions independent of fleet dynamics."""
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd
from evcn_release.recording import rebuild_strandings, served_utilisation


class RecordingTests(unittest.TestCase):
    def test_no_charging_events_yields_zero_served_uf(self):
        stations = pd.DataFrame({"station_id": [1], "district_id": [1], "num_chargers": [2]})
        aggregates = pd.DataFrame({"day": [1], "district_id": [1], "time_bin": [0], "uf": [0]})
        result, report = served_utilisation(pd.DataFrame(), stations, aggregates)
        self.assertEqual(result.uf.iloc[0], 0)
        self.assertEqual(report["served_public_sessions"], 0)

    def test_empty_engine_stranding_header(self):
        columns = ["agent_id", "day", "reason", "soc_start_percent", "soc_end_percent", "start_time_h", "end_time_h",
                   "destination_district", "destination_node", "destination_label", "movement_outcome"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pd.DataFrame(columns=columns).to_csv(root / "movement_events.csv", index=False)
            pd.DataFrame(columns=["agent_id", "day", "time_h", "district_id"]).to_csv(root / "stranded_events.csv", index=False)
            rows, report = rebuild_strandings(root, {})
            self.assertEqual(len(rows), 0)
            self.assertEqual(report["retained_idle_records"], 0)

    def test_first_qualifying_trip_and_idle_rules(self):
        columns = ["agent_id", "day", "reason", "soc_start_percent", "soc_end_percent", "start_time_h", "end_time_h",
                   "destination_district", "destination_node", "destination_label", "movement_outcome"]
        values = [
            [1, 1, "activity_trip", 30, 4.9, 1, 2, 2, 20, "W", "arrived"],
            [1, 1, "activity_trip", 4.9, 0, 3, 4, 3, 30, "S", "arrived"],
            [1, 2, "activity_trip", 30, 0, 1, 2, 2, 20, "W", "arrived"],
            [2, 1, "activity_trip", 30, 5, 1, 2, 2, 20, "W", "arrived"],
            [3, 1, "return_to_plan_start", 4, 0, 1, 2, 2, 20, "H", "arrived"],
            [4, 1, "return_to_plan_start", 5, 0, 1, 2, 2, 20, "H", "arrived"],
            [5, 1, "activity_trip", 30, 0, 1, 2, 2, 20, "W", "simulation_horizon"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pd.DataFrame(values, columns=columns).to_csv(root / "movement_events.csv", index=False)
            pd.DataFrame([[8, 1, 23, 1, 10, "H", "battery_depleted_idle", 0]],
                         columns=["agent_id", "day", "time_h", "district_id", "node_id", "location_label", "reason", "soc_percent"]).to_csv(root / "stranded_events.csv", index=False)
            rows, report = rebuild_strandings(root, {"charging_parameters": {"stranded_soc_floor_percent": 5}})
            self.assertEqual(report["trip_end_records"], 3)
            self.assertEqual(report["retained_idle_records"], 1)
            self.assertEqual(set(zip(rows.agent_id, rows.day)), {(1, 1), (1, 2), (4, 1), (8, 1)})
            self.assertEqual(rows[(rows.agent_id == 1) & (rows.day == 1)].iloc[0].soc_percent, 4.9)

    def test_served_uf_uses_station_arrival_and_prequeue_window(self):
        events = pd.DataFrame({"location_kind": ["public", "home"], "station_id": [1, 1],
                               "energy_needed_kwh": [9, 100], "requested_grid_power_kw": [10, 10],
                               "available_charge_window_h": [0.25, 1], "queue_wait_h": [0.25, 0],
                               "absolute_station_arrival_h": [0.25, 0], "absolute_request_h": [1, 0]})
        stations = pd.DataFrame({"station_id": [1], "district_id": [1], "num_chargers": [2]})
        aggregates = pd.DataFrame({"day": [1, 1], "district_id": [1, 1], "time_bin": [0, 1], "uf": [99, 99]})
        result, report = served_utilisation(events, stations, aggregates)
        # One served arrival / 0.5 h, two ports, duration min(1h,0.25+0.25h).
        self.assertEqual(result.uf.iloc[0], 0.5)
        self.assertEqual(result.uf.iloc[1], 0)
        self.assertEqual(report["served_public_sessions"], 1)
        self.assertEqual(result.uf_recorded_all_requests.tolist(), [99, 99])


if __name__ == "__main__":
    unittest.main()
