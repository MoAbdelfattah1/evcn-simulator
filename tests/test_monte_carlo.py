import csv
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from evcn_release.cli import parser
from evcn_release import monte_carlo as command
from evcn_release.result_metrics import monte_carlo as M

RESOURCES = Path(command.ROOT)


class MonteCarloResourceTests(unittest.TestCase):
    def test_seed_lists_are_complete_and_ordered(self):
        sets = list(csv.DictReader((RESOURCES / "outage_sets.csv").open()))
        self.assertEqual(len(sets), 786)
        self.assertEqual([int(r["order"]) for r in sets], list(range(1, 787)))
        self.assertEqual(sum(r["paper_set"] == "yes" for r in sets), 300)
        self.assertEqual([int(r["seed"]) for r in sets[:10]], [42 + 100000 * k for k in range(10)])
        self.assertEqual(len({r["seed"] for r in sets}), 786)
        runs = list(csv.DictReader((RESOURCES / "normal_21_day_runs.csv").open()))
        self.assertEqual(len(runs), 300)
        self.assertEqual(len({r["seed"] for r in runs}), 300)
        files = list(csv.DictReader((RESOURCES / "outage_set_measurements.csv").open()))
        self.assertEqual(len(files), 786 * 12)
        self.assertTrue(all(len(r["sha256"]) == 64 for r in files))

    def test_printed_references_are_roundings_of_their_full_values(self):
        import pandas as pd
        P = pd.read_csv(RESOURCES / "approved_references" / "printed_values.csv", float_precision="round_trip")
        P = P[P.printed_number.notna()]
        self.assertEqual(len(P), 536)
        for r in P.itertuples(index=False):
            self.assertTrue(command._printed_matches(r.full_precision, r.printed_number, r.decimals), r)


class MonteCarloStatisticsTests(unittest.TestCase):
    def test_bootstrap_trace_uses_the_extreme_of_the_mean(self):
        rng = np.random.default_rng(1)
        X = rng.normal(1.0, 0.1, size=(40, 12))
        D = M.bootstrap_trace({"q": (X, False), "low": (X, True)}, [10, 40])
        top = D[(D.quantity == "q") & (D.n == 40)].iloc[0]
        self.assertEqual(top.point, float(np.max(X.mean(0))))
        self.assertLessEqual(top.ci_lo, top.point)
        self.assertGreaterEqual(top.ci_hi, top.point)
        low = D[(D.quantity == "low") & (D.n == 10)].iloc[0]
        self.assertEqual(low.point, float(np.min(X[:10].mean(0))))
        again = M.bootstrap_trace({"q": (X, False), "low": (X, True)}, [10, 40])
        self.assertTrue(D[["point", "ci_lo", "ci_hi"]].equals(again[["point", "ci_lo", "ci_hi"]]))

    def test_order_statistics_with_ten_runs_are_the_lowest_and_highest(self):
        x = np.arange(10.0)
        s = M.run_summary(x)
        self.assertEqual((s["p05"], s["p95"]), (0.0, 9.0))
        self.assertEqual(M.law_quantile(np.arange(300.0), 0.05), 15.0)
        self.assertEqual(M.law_quantile(np.arange(300.0), 0.95), 285.0)

    def test_checkpoints_end_with_the_number_of_sets(self):
        self.assertEqual(command._checkpoints(300), [10, 25, 50, 100, 150, 200, 250, 300])
        self.assertEqual(command._checkpoints(786)[-2:], [300, 786])
        self.assertEqual(command._checkpoints(12), [10, 12])


class MonteCarloCommandTests(unittest.TestCase):
    def test_commands_parse(self):
        args = parser().parse_args(["monte-carlo", "outage", "--measurement-root", "/a", "--measurement-root", "/b",
                                    "--sets", "300", "--output", "/new"])
        self.assertEqual(args.measurement_root, ["/a", "/b"])
        self.assertEqual(args.sets, 300)
        args = parser().parse_args(["monte-carlo", "normal", "--level-records", "/l", "--service-records", "/s", "--output", "/n"])
        self.assertEqual(args.monte_carlo, "normal")

    def test_existing_output_is_never_used(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                command._new_directory(temporary)

    def test_missing_measurements_stop_before_any_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            out = base / "new"
            args = parser().parse_args(["monte-carlo", "outage", "--measurement-root", str(base / "empty"),
                                        "--sets", "2", "--output", str(out)])
            with self.assertRaises(FileNotFoundError):
                command.outage(args)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
