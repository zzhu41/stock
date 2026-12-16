"""Independent next-open accounting checks against the frozen market inputs."""
import json
import unittest

import numpy as np

from v10_live.data import SEED_DIR, _load_seed
from v12_live.constants import ASSETS
from research.dynamic_20261216 import data, open_prices


class OpenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        arrays, cls.meta, _ = data.load()
        cls.tr = arrays["features"][:, :, cls.meta["feature_names"].index("close")]
        cls.opening, cls.close, cls.basis = open_prices.prices(cls.meta)

    def test_shapes_dates_and_absent_quotes(self):
        for matrix in (self.opening, self.close, self.basis):
            self.assertEqual(matrix.shape, self.tr.shape)
            self.assertTrue(np.all(matrix[np.isfinite(matrix)] > 0))
        for j, code in enumerate(self.meta["assets"]):
            if code in ASSETS:
                np.testing.assert_array_equal(np.isfinite(self.opening[:, j]), np.isfinite(self.tr[:, j]))
                np.testing.assert_array_equal(np.isfinite(self.close[:, j]), np.isfinite(self.tr[:, j]))
            else:
                for matrix in (self.opening, self.close, self.basis):
                    self.assertTrue(np.isnan(matrix[:, j]).all())
        j = self.meta["assets"].index("510500")
        for date in ("2015-04-13", "2015-04-14"):
            i = self.meta["dates"].index(date)
            self.assertTrue(all(np.isnan(x[i, j]) for x in (self.opening, self.close, self.basis)))

    def test_raw_overnight_intraday_and_signal_basis(self):
        # Independently read raw O/C in Tencent's order and the archived
        # combined action audit (the implementation uses two event lists).
        seed, ext = _load_seed(), open_prices._extension()
        self.assertEqual(ext["cache_sha256"], data.CACHE_SHA256)
        days = {t: i for i, t in enumerate(self.meta["dates"])}
        splits = dividends = count = 0
        for code in ASSETS:
            j = self.meta["assets"].index(code)
            audit = seed["assets"][code]["diagnostics"]["actions"]
            events = {e["date"]: (e["split_ratio"], e["cash_per_old_share"]) for e in audit}
            source = SEED_DIR / "results" / "price_audit" / (code + "_raw_2010-01-01_" + seed["end"] + ".json")
            rows = []
            for date, raw_open, raw_close, high, low, volume, *_ in json.loads(source.read_bytes())["rows"]:
                o, c = float(raw_open), float(raw_close)
                self.assertTrue(float(low) <= min(o, c) <= max(o, c) <= float(high))
                self.assertGreater(float(volume), 0)
                rows.append((date, o, c, *events.get(date, (1., 0.))))
            self.assertEqual(len(ext["assets"][code]), 51)
            rows.extend(ext["assets"][code])
            prev = None
            for date, o, c, ratio, cash in rows:
                if date not in days:
                    # Only pre-benchmark quotes are outside the common axis.
                    self.assertLess(date, self.meta["dates"][0])
                    continue
                i = days[date]
                splits += ratio != 1
                dividends += cash != 0
                count += 1
                self.assertAlmostEqual(self.close[i, j] / self.opening[i, j], c / o, places=13)
                if prev is not None:
                    growth = (ratio * o + cash) / previous_raw
                    self.assertAlmostEqual(self.opening[i, j] / self.close[prev, j], growth, places=13)
                    self.assertAlmostEqual(self.basis[i, j] / self.tr[prev, j], growth, places=13)
                    self.assertAlmostEqual(self.tr[i, j] / self.tr[prev, j],
                                           (ratio * c + cash) / previous_raw, places=13)
                prev, previous_raw = i, c
        self.assertEqual((count, splits, dividends), (27730, 4, 35))

    def test_today_close_cannot_change_open_or_signal_basis(self):
        rows = [("a", 10., 12., 1., 0.), ("b", 5., 7., 2., 1.), ("c", 6., 8., 1., 0.)]
        first, ex, following = open_prices._marks(rows)
        self.assertTrue(np.isnan(first[3]))
        self.assertAlmostEqual(ex[1], 11.)
        self.assertAlmostEqual(ex[2], 11. * 7/5)
        self.assertAlmostEqual(ex[3], 11/12)
        self.assertAlmostEqual(following[1], 11. * 6/5)
        self.assertAlmostEqual(following[3], (15/12) * (6/7))
        changed = list(open_prices._marks(rows[:1] + [("b", 5., 70., 2., 1.)]))[-1]
        self.assertEqual((changed[1], changed[3]), (ex[1], ex[3]))
        self.assertNotEqual(changed[2], ex[2])

    def test_prefix_replay_after_suspension(self):
        end = self.meta["dates"].index("2015-04-15") + 1
        truncated = dict(self.meta, dates=self.meta["dates"][:end])
        for prefix, full in zip(open_prices.prices(truncated), (self.opening, self.close, self.basis)):
            np.testing.assert_array_equal(prefix, full[:end])


if __name__ == "__main__":
    unittest.main()
