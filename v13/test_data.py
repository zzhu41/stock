"""Offline checks against the frozen V12-R2 release and known market data."""
import unittest
from unittest.mock import patch

import numpy as np

from v12.reference import DatedValues
from v13 import data


class DataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arrays, cls.meta, cls.config = data.load_dataset(include_snapshot=True)

    def test_archive_paths_unchanged(self):
        audits = data._check_archived_paths(self.arrays, self.meta, self.config)
        self.assertEqual(len(audits), 4)
        self.assertTrue(all(row["observations"] == 3097 for row in audits.values()))

    def test_snapshot_is_opt_in_and_causal(self):
        with patch.object(data, "_local_market", side_effect=AssertionError):
            closed, metadata, _ = data.load_dataset()
        self.assertEqual(metadata["dates"][-1], "2026-12-11")
        self.assertIsNone(metadata["provisional_date"])
        self.assertEqual(self.meta["dates"], metadata["dates"] + ["2026-12-14"])
        self.assertEqual(self.meta["completed_through"], metadata["dates"][-1])
        self.assertEqual(self.meta["provisional_date"], "2026-12-14")
        self.assertEqual(set(self.meta["quote_timestamps"]), set(data.ASSETS))
        self.assertEqual(self.meta["missing_extension_quotes"], [])
        for key, values in closed.items():
            axis = 1 if key in ("orders", "scores") else 0
            prefix = np.delete(self.arrays[key], -1, axis=axis)
            np.testing.assert_array_equal(values, prefix)

    def test_previous_own_quote_risk_and_snapshot(self):
        values = DatedValues(self.arrays, self.meta, self.config)
        begin = self.meta["dates"].index("2026-09-28")
        self.assertEqual(len(self.meta["dates"]) - begin, 51)
        for code in data.ASSETS:
            prices = self.arrays["features"][:, values.asset_index[code], values.fields["close"]]
            for day in range(begin, len(prices)):
                own = prices[:day][np.isfinite(prices[:day])]
                returns = own[-60:] / own[-61:-1] - 1.
                prior = max(np.std(returns), np.std(returns[-20:]))
                self.assertAlmostEqual(prior, values.value(day, code, "vol20"), places=13)
        self.assertEqual(values.ranked(-1)[0], "513120")
        self.assertAlmostEqual(values.score(-1, "513120"), 39.245174392975606)
        self.assertAlmostEqual(values.value(-1, "513120", "volume_ratio"), .5552324062261573)

    def test_missing_quote_not_backfilled(self):
        import json
        market = json.loads(data.MARKET.read_bytes())
        rows = market["bars"]["159915"]
        deleted = rows.pop(-2)
        with patch.object(data, "_local_market", return_value=market):
            arrays, meta, config = data.load_dataset(local=True)
        values = DatedValues(arrays, meta, config)
        self.assertEqual(meta["missing_extension_quotes"], [dict(date=deleted[0], asset="159915")])
        self.assertTrue(np.isnan(values.price(-2, "159915")))
        self.assertFalse(values.informed(-2, "159915"))
        self.assertAlmostEqual(values.value(-1, "159915", "ret1"), rows[-1][1] / rows[-2][1] - 1.)


if __name__ == "__main__":
    unittest.main()
