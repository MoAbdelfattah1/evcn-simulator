import base64
import gzip
import json
from pathlib import Path
import re
import tempfile
import unittest

from evcn_release import dashboard_map as D

DASHBOARD = Path(__file__).resolve().parents[1] / "evcn_dashboard"


def read_data_file(path: Path):
    match = re.search(r'EVCN_RECORDED\.put\("([^"]+)","([^"]+)"\)', path.read_text(encoding="utf-8"))
    return match.group(1), json.loads(gzip.decompress(base64.b64decode(match.group(2))))


class ShippedMapTests(unittest.TestCase):
    def test_shipped_six_district_map_holds_outlines_only(self):
        name, data = read_data_file(DASHBOARD / "data" / "maps_six.js")
        self.assertEqual(name, "maps_six")
        self.assertEqual(len(data["areas"]), 6)
        self.assertEqual((data["nodes"], data["edges"], data["stations"]), ([], [], []))
        self.assertEqual(data["places"], {"home": {}, "work": {}, "shop": {}})

    def test_reference_holds_checksums_only(self):
        ref = json.loads(D.REFERENCE.read_text(encoding="utf-8"))
        self.assertEqual(set(ref["parts"]), set(D.PARTS))
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}", value) for value in ref["parts"].values()))
        self.assertTrue(all(isinstance(value, int) for value in ref["counts"].values()))


class LayerTests(unittest.TestCase):
    def _network(self, folder: Path) -> None:
        (folder / "district_nodes.csv").write_text("node,district_id,x,y\n1,1,0.0,0.0\n2,1,0.1,0.0\n3,2,0.1,0.2\n")
        (folder / "district_links.csv").write_text(
            "init_node,term_node,district_id,length_km,speed_limit_kmh,is_interdistrict\n1,2,1,3.0,30.0,False\n2,3,2,5.0,50.0,True\n")
        (folder / "district_stations.csv").write_text("station_id,node,district_id,num_chargers,x,y\n2,3,2,4,0.1,0.2\n1,1,1,10,0.0,0.0\n")
        (folder / "population.csv").write_text("agent_id,home_node,work_node,shop_node\n1,1,2,3\n2,1,,3\n3,2,2,3\n")

    def test_layer_positions_roads_stations_and_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._network(folder)
            layer = D.build_layer(folder, folder / "population.csv", {"50": 0.5, "150": 0.5}, 42)
        self.assertEqual(layer["nodes"], [[1, -1.5, -3.0, 1], [2, 1.5, -3.0, 1], [3, 1.5, 3.0, 2]])
        self.assertEqual(layer["edges"], [[1, 2, 0, 1, 3.0, 30.0], [2, 3, 1, 2, 5.0, 50.0]])
        self.assertEqual([s[:5] for s in layer["stations"]], [[1, -1.5, -3.0, 1, 10], [2, 1.5, 3.0, 2, 4]])
        self.assertEqual(sorted(s[5] for s in layer["stations"]), [50, 150])
        self.assertEqual(layer["places"], {"home": {"1": 2, "2": 1}, "work": {"2": 2}, "shop": {"3": 3}})
        self.assertEqual(layer["places_max"], {"home": 2, "work": 2, "shop": 3})
        name, decoded = read_data_file_text(D.data_file_text(layer))
        self.assertEqual((name, decoded), (D.DATA_NAME, layer))

    def test_a_different_map_is_reported(self):
        ref = json.loads(D.REFERENCE.read_text(encoding="utf-8"))
        layer = {"nodes": [], "edges": [], "stations": [], "places": {}, "places_max": {}}
        self.assertEqual(D.differing_parts(layer, ref), list(D.PARTS))

    def test_a_folder_without_the_dashboard_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                D._dashboard(tmp)


def read_data_file_text(text: str):
    match = re.search(r'EVCN_RECORDED\.put\("([^"]+)","([^"]+)"\)', text)
    return match.group(1), json.loads(gzip.decompress(base64.b64decode(match.group(2))))


if __name__ == "__main__":
    unittest.main()
