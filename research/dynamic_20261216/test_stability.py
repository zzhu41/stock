"""Independent small-path checks for the batched circular bootstrap."""
import json
import unittest

import numpy as np

from research.dynamic_20261216.stability import assess


def _dates(n):
    return [str(np.datetime64("2014-01-02") + i) for i in range(n)]


class StabilityTest(unittest.TestCase):
    def test_against_direct_synchronised_resampling(self):
        # 67 days require wraparound and a truncated 7-day last block.
        n = 67
        r = np.random.default_rng(93).normal(0, .009, (4, n))
        saved = r.copy()
        names = ["B1T0", "B0T0", "B1T1", "B0T1"]
        out = assess(r, names, _dates(n), "B1T1")
        np.testing.assert_array_equal(r, saved)
        json.dumps(out, allow_nan=False)
        for length in (20, 60):
            check = out["blocks"][str(length)]
            rng = np.random.default_rng(20261216 + length)
            starts = rng.integers(n, size=(2000, (n+length-1)//length))
            idx = (starts[..., None] + np.arange(length)).reshape(2000, -1)[:, :n] % n
            excess = np.log1p(r) - np.log1p(r[1])
            mean = excess.mean(axis=1)
            null = excess[:, idx].mean(axis=2) - mean[:, None]
            p = (1 + int((null.max(axis=0) >= mean.max()).sum())) / 2001
            self.assertEqual(check["white_p"], p)

            path = np.cumprod(1 + r[[1, 2]][:, idx], axis=2)
            growth = path[:, :, -1] ** (244/n)
            peak = np.maximum.accumulate(np.maximum(path, 1.), axis=2)
            dd = (1 - path/peak).max(axis=2)
            for key, vals in (("cagr_diff_ci95", growth[1]-growth[0]),
                              ("mdd_improvement_ci95", dd[0]-dd[1])):
                np.testing.assert_allclose(check[key], np.percentile(vals, [2.5, 97.5]),
                                           atol=1e-13, rtol=1e-12)

    def test_identity_and_no_positive_excess(self):
        a = np.linspace(-.02, .01, 80)
        out = assess([a, a, a-.001], ["B0T0", "B1T1", "B2T1"], _dates(80), "B1T1")
        for block in out["blocks"].values():
            self.assertEqual(block["white_p"], 1)
            self.assertEqual(block["mdd_improvement_ci95"], [0., 0.])
            self.assertEqual(block["cagr_diff_ci95"], [0., 0.])
        self.assertEqual(out["concentration"]["best_days"], [])
        self.assertIsNone(out["concentration"]["share_positive_log_excess"])
        self.assertIsNone(out["concentration"]["share_net_log_excess"])

    def test_concentration_neutralises_relative_days_and_keeps_starting_peak(self):
        dates = _dates(4)
        r = [[-.10, .01, .02, .03], [-.05, .01, .06, .02]]
        out = assess(r, ["B0T0", "B1T1"], dates, "B1T1")
        self.assertAlmostEqual(out["observed"]["mdd_improvement"], .05)
        c = out["concentration"]
        self.assertEqual([d["date"] for d in c["best_days"]], [dates[0], dates[2]])
        self.assertAlmostEqual(c["share_positive_log_excess"], 1.)
        self.assertGreater(c["share_net_log_excess"], 1.)
        self.assertAlmostEqual(c["without_best_two"]["relative_return"], 1.02/1.03-1)
        self.assertIsNone(out["blocks"]["20"]["white_p"])
        self.assertIsNone(out["blocks"]["60"]["mdd_improvement_ci95"])

    def test_invalid_panel(self):
        for panel, names, dates in (([[0], [1]], ["B0T0", "B1T1"], _dates(2)),
                                    ([[0], [1]], ["B0T0", "B0T0"], _dates(1)),
                                    ([[0], [1]], ["B1T1", "B1T2"], _dates(1)),
                                    ([[0], [-1]], ["B0T0", "B1T1"], _dates(1)),
                                    ([[0], [np.nan]], ["B0T0", "B1T1"], _dates(1)),
                                    ([[0, 1], [0, 1]], ["B0T0", "B1T1"], _dates(2)[::-1])):
            with self.assertRaises(ValueError):
                assess(panel, names, dates, "B1T1")


if __name__ == "__main__":
    unittest.main()
