"""Reporting-grid labels and pooled-observation meaning."""
import unittest
import numpy as np
from evcn_release.result_metrics.simulator_service import indicator_frame


class ServiceReportingTests(unittest.TestCase):
    def test_network_pool_divides_sums_instead_of_averaging_area_means(self):
        results = {
            1: {"rS": np.array([1.]), "rN": np.array([1.]), "wS": np.array([0.]), "wN": np.array([1.])},
            2: {"rS": np.array([1.]), "rN": np.array([3.]), "wS": np.array([120.]), "wN": np.array([3.])},
        }
        frame = indicator_frame(results, np.array([0.]), 62.166666666666664, 2)
        pool = frame[frame.unit_id == "0"].iloc[0]
        self.assertEqual(pool.connection_reliability, 0.5)
        self.assertEqual(pool.waiting_time_min, 30.)
        self.assertEqual(pool.absolute_interval_end_h - pool.absolute_time_h, 0.5)

    def test_no_observations_distinguishes_missing_reliability_from_zero_wait(self):
        results = {1: {key: np.zeros(1) for key in ["rS", "rN", "wS", "wN"]}}
        frame = indicator_frame(results, np.array([0.]), 0., 0)
        self.assertTrue(np.isnan(frame.connection_reliability.iloc[0]))
        self.assertEqual(frame.waiting_time_min.iloc[0], 0.)


if __name__ == "__main__":
    unittest.main()
