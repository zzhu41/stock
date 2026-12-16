"""Offline tests, including true own-quote history and unchanged legacy paths."""
import unittest

import numpy as np

from research.dynamic_20261216 import data
from v12.reference import DatedValues
from v13 import data as original
from v13.engine import simulate


class IndicatorTest(unittest.TestCase):
    def test_every_indicator_uses_only_the_prefix(self):
        rng = np.random.default_rng(216)
        p = np.exp(rng.normal(0., .02, 900).cumsum())
        v = rng.uniform(1., 100., len(p))
        complete = data._own(p, v)
        for n in (14, 269, 500, 749, 795):
            short = data._own(p[:n], v[:n])
            for field in complete:
                np.testing.assert_array_equal(complete[field][:n], short[field], err_msg=field)

    def test_maturity_and_flat_values(self):
        row = data._own(np.ones(800), np.ones(800))
        for field, first in dict(ma500=500, pct250=500, pct500=750, volume_pct=271,
                                 vol5=6, er5=6, rsi14=15, slope250=310).items():
            self.assertEqual(np.flatnonzero(np.isfinite(row[field]))[0], first - 1)
        for field in ("pct250", "pct500", "volume_pct"):
            self.assertEqual(row[field][-1], .5)
        self.assertEqual(row["er5"][-1], 0.)
        self.assertEqual(row["rsi14"][-1], 50.)
        self.assertEqual(data._rank(np.r_[np.arange(250.), 125.])[-1], 125.5/250)

    def test_signed_efficiency_and_windows(self):
        p = np.arange(1., 801.)
        results = data._own(p, p)
        self.assertEqual(results["er5"][-1], 1.)
        self.assertEqual(results["rsi14"][-1], 100.)
        self.assertEqual(results["dd5"][-1], 0.)
        self.assertAlmostEqual(results["slope250"][-1], p[-250:].mean()/p[-310:-60].mean()-1)
        self.assertAlmostEqual(results["vol5"][-1], np.std(p[-5:]/p[-6:-1]-1))
        self.assertAlmostEqual(results["bounce60"][-1], p[-1]/p[-60]-1)
        self.assertEqual(results["volume_pct"][-1], 0.)
        down = data._own(p[::-1], p)
        self.assertEqual(down["er5"][-1], -1.)
        self.assertEqual(down["rsi14"][-1], 0.)
        self.assertEqual(down["bounce20"][-1], 0.)
        self.assertEqual(down["dd20"][-1], 1./20-1)


class MarketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.m, cls.c = data.load()
        cls.values = DatedValues(cls.a, cls.m, cls.c)

    def test_frozen_paths_and_v13_inputs(self):
        original._check_archived_paths(self.a, self.m, self.c)
        a, m, c = original.load_dataset()
        self.assertEqual(self.c, c)
        self.assertEqual(self.m["dates"][:-1], m["dates"])
        self.assertEqual(self.m["dates"][-1], "2026-12-14")
        self.assertIsNone(self.m["provisional_date"])
        self.assertFalse(self.m["missing_extension_quotes"])
        self.assertEqual(len(self.values.fields), len(self.m["feature_names"]))
        n = m["frozen_observations"]
        np.testing.assert_array_equal(self.a["features"][:n, :, :len(m["feature_names"])], a["features"][:n])
        for f in m["extension_feature_names"]:
            i = m["feature_names"].index(f)
            np.testing.assert_array_equal(self.a["features"][n:-1, :, i], a["features"][n:, :, i])
        for name in ("scores", "orders"):
            np.testing.assert_array_equal(self.a[name][:, :-1], a[name])
        expected = simulate(a, m, c)
        actual = simulate(self.a, self.m, self.c)
        np.testing.assert_array_equal(actual["returns"][:-1], expected["returns"])

    def test_missing_quote_does_not_shorten_own_windows(self):
        d, code = self.values, "510500"
        day = self.m["dates"].index("2015-04-15")
        for offset in (1, 2):
            self.assertTrue(np.isnan(d.value(day-offset, code, "ma20")))
        prices = self.a["features"][:day+1, d.asset_index[code], d.fields["close"]]
        p = prices[np.isfinite(prices)]
        self.assertAlmostEqual(d.value(day, code, "ma20"), p[-1]/p[-20:].mean()-1)
        self.assertAlmostEqual(d.value(day, code, "er5"), (p[-1]-p[-6])/np.abs(np.diff(p[-6:])).sum())
        first = self.m["dates"].index("2014-01-02")
        self.assertLess(first, 500)
        # 159915 has 109 quotes before the benchmark clock began.
        self.assertTrue(np.isfinite(d.value(first+10, "159915", "ma500")))

    def test_completed_market_fields_and_observed_breadth(self):
        d = self.values
        for day in (self.m["dates"].index("2015-04-13"), -1):
            valid = [code for code in self.c["stock_pool"] if d.informed(day, code)]
            breadth = sum(d.value(day, code, "ma20") > 0 for code in valid)/len(valid)
            self.assertEqual(d.value(day, "510300", "breadth20"), breadth)
        self.assertEqual(d.value(-1, "510300", "breadth20"), 4/7)
        self.assertEqual(d.price(-1, "510300"), 1.9783569064849822)
        for code in original.ASSETS:
            self.assertTrue(all(np.isfinite(d.value(-1, code, f)) for f in data.FIELDS))
            for f in ("dd5", "dd20", "dd60"):
                self.assertLessEqual(d.value(-1, code, f), 0.)
            for f in ("bounce20", "bounce60"):
                self.assertGreaterEqual(d.value(-1, code, f), 0.)


if __name__ == "__main__":
    unittest.main()
