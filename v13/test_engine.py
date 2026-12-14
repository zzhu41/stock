"""Offline checks of V13 accounting, signal timing and protection rules."""
import math
import unittest

import numpy as np

from v10_deep.tests.test_native import A, B, X, AI, F, CASH, GOLD, config, inputs, prices, put
from v12.reference import run_reference
from v13.data import load_dataset
from v13.engine import simulate
from v13.policy import Settings


def dip(arrays, index, fall=.08, sigma=.02, volume=False):
    for key, value in dict(mom5=-fall, vol20=sigma, ma250=-.15 if volume else -.25,
                           volume_ratio=2.1 if volume else 1.).items():
        arrays["features"][index, AI[B], F[key]] = value


class ScenarioTest(unittest.TestCase):
    def setUp(self):
        self.a, self.m = inputs(9)
        self.c = config(crash_mask=5, panic=1.4, panic_mode="volatility", min_hold=2)

    def trace(self, **kwargs):
        return simulate(self.a, self.m, self.c, **kwargs)["trace"]

    def test_dip_thresholds_scale_up_only_in_high_volatility(self):
        for volume, floor in ((False, .08), (True, .04)):
            for vol, multiple, triggered in ((.01, .95, False), (.02, 1., True),
                                              (.04, 1.1, False), (.04, 1.5, True)):
                with self.subTest(volume=volume, sigma=vol, multiple=multiple):
                    dip(self.a, 0, floor * multiple, vol, volume)
                    row = self.trace()[0]
                    self.assertEqual(row["crash"], triggered)
                    self.assertEqual(row["holding"], B if triggered else A)
                    if triggered:
                        expected = 1/math.sqrt(2) if vol == .02 else 1.5/2
                        self.assertAlmostEqual(row["weight"], expected)

    def test_dip_profit_resize_keeps_original_peak_age_and_expiry(self):
        dip(self.a, 0)
        prices(self.a, B, [100, 110, 108, 107, 108, 109, 109, 109, 109])
        r = self.trace()
        self.assertEqual(r[1]["reason"], "dip_profit")
        self.assertTrue(r[1]["filled"])
        self.assertFalse(r[1]["switched"])
        self.assertAlmostEqual(r[1]["weight"], math.sqrt(5/2) * .02 / .1)
        self.assertAlmostEqual(r[2]["move"], .08)
        self.assertAlmostEqual(r[2]["peak_gain"], .10)
        self.assertEqual([t["age"] for t in r[:6]], [0, 1, 2, 3, 4, 0])
        self.assertEqual(r[5]["holding"], A)

    def test_failed_dip_waits_in_cash_until_expiry(self):
        dip(self.a, slice(None))
        prices(self.a, B, [100, 99, 98, 97, 96, 95, 94, 93, 92])
        r = self.trace()
        self.assertEqual([t["holding"] for t in r[:7]], [B, B, B, CASH, CASH, A, B])
        self.assertEqual([t["reason"] for t in r[3:5]], ["dip_failure", "dip_wait"])
        self.assertFalse(r[5]["crash"])
        self.assertTrue(r[6]["crash"])

    def test_lag_counts_returns_after_fill_and_uses_fill_price(self):
        dip(self.a, 0)
        prices(self.a, B, [110, 100, 99, 98, 97, 96, 95, 94, 93])
        r = self.trace(lag=1, fee=.0011)
        self.assertFalse(r[0]["filled"])
        self.assertAlmostEqual(r[1]["cost"], .0022)
        self.assertEqual(r[1]["age"], 0)
        self.assertAlmostEqual(r[2]["move"], 0.)
        # The first three post-entry down days finish on day 4. Sell on 5.
        self.assertEqual([t["holding"] for t in r[1:7]], [B, B, B, B, CASH, A])
        self.assertEqual(r[5]["reason"], "dip_failure")
        self.assertEqual(r[5]["signal_date"], r[4]["date"])
        self.assertAlmostEqual(r[5]["move"], -.03)

    def test_one_shock_does_not_force_exit_and_recovery_preserves_lock(self):
        dip(self.a, 0)
        prices(self.a, B, [100, 95, 96, 95, 94, 105, 106, 107, 108])
        r = self.trace()
        self.assertTrue(r[1]["panic"])
        self.assertEqual([t["holding"] for t in r[:5]], [B]*5)

    def test_missing_cash_blocks_entry_without_fake_lock(self):
        dip(self.a, 1)
        prices(self.a, CASH, [100, np.nan] + [100]*7)
        r = self.trace()
        self.assertTrue(r[1]["blocked"])
        self.assertEqual(r[1]["target"], B)
        self.assertEqual(r[1]["units"], r[0]["units"])
        self.assertEqual(r[1]["cost"], 0.)
        self.assertFalse(r[2]["protected"])
        self.assertEqual(r[2]["age"], 2)

    def test_missing_cash_delays_failure_until_it_can_be_settled(self):
        dip(self.a, 0)
        prices(self.a, B, [100, 99, 98, 97, 96, 95, 94, 93, 92])
        prices(self.a, CASH, [100]*3 + [np.nan] + [100]*5)
        r = self.trace()
        self.assertTrue(r[3]["blocked"])
        self.assertEqual(r[3]["missing"], [CASH])
        self.assertEqual(r[3]["holding"], B)
        self.assertEqual(r[3]["units"], r[2]["units"])
        self.assertEqual(r[4]["holding"], CASH)
        self.assertEqual(r[4]["reason"], "dip_failure")
        self.assertEqual(r[5]["holding"], A)

    def test_missing_owned_risk_quote_carries_mark_then_catches_up(self):
        prices(self.a, A, [100, 110, np.nan] + [120]*6)
        self.a["scores"][:, 2:, AI[B]] = 60.
        r = self.trace(settings=Settings(fixed=.5), fee=0.)
        self.assertEqual(r[2]["missing"], [A])
        self.assertTrue(r[2]["blocked"])
        self.assertEqual(r[2]["units"], r[0]["units"])
        self.assertAlmostEqual(r[2]["nav"], 1.05)
        self.assertAlmostEqual(r[3]["pretrade"], 1.1)
        self.assertEqual(r[3]["holding"], B)

    def test_lag_missing_target_does_not_set_age_or_protection(self):
        dip(self.a, 1)
        prices(self.a, B, [100, 100, np.nan] + [100]*6)
        r = self.trace(lag=1)
        self.assertTrue(r[2]["blocked"])
        self.assertEqual(r[2]["holding"], A)
        self.assertFalse(r[3]["protected"])
        self.assertEqual(r[3]["age"], 2)

    def test_drift_cost_and_minimum_ordinary_holding_period(self):
        prices(self.a, A, [100, 110] + [120]*7)
        prices(self.a, CASH, [100] + [110]*8)
        self.a["scores"][:, 1:, AI[B]] = 60.
        r = self.trace(settings=Settings(fixed=.5), fee=.0011)
        self.assertEqual(r[0]["cost"], 0.)
        self.assertEqual(r[0]["units"], r[1]["units"])
        self.assertEqual(r[2]["holding"], B)
        self.assertAlmostEqual(r[2]["pretrade"], 1.15)
        # Sell 0.60 of A, buy 0.575 of B and buy 0.025 of cash ETF.
        self.assertAlmostEqual(r[2]["turnover"], 1.2/1.15)
        self.assertAlmostEqual(r[2]["cost"], 1.2 * .0011)
        self.assertAlmostEqual(r[2]["nav"], 1.15 - 1.2 * .0011)

    def test_trend_giveback_reduces_exposure_then_recovery_restores_it(self):
        prices(self.a, A, [100, 110, 106, 110] + [110]*5)
        self.c["panic"] = 0.
        self.a["features"][2, AI[A], F["mom5"]] = -.02
        r = self.trace()
        self.assertAlmostEqual(r[2]["weight"], .02/(1 - 106/110))
        self.assertEqual(r[2]["holding"], A)
        self.assertAlmostEqual(r[3]["weight"], 1.)
        self.assertEqual(r[3]["age"], 3)

    def test_negative_fallback_scales_by_score_and_volatility(self):
        self.c["fallback_mode"] = "rank"
        for code in (A, B, GOLD, X):
            put(self.a, code, "mom20", -.08)
        self.a["scores"][:, :, AI[GOLD]] = -2.
        self.a["scores"][:, 1:, AI[X]] = -1.
        put(self.a, X, "vol20", .04)
        r = self.trace()
        self.assertEqual(r[0]["holding"], X)
        self.assertAlmostEqual(r[0]["weight"], .025/.04)
        self.assertAlmostEqual(r[1]["weight"], .025/.04/(1 + .08/(.04*math.sqrt(20))))

    def test_lag_trade_band_and_decision_do_not_use_execution_close(self):
        base = self.trace(settings=Settings(fixed=.5), lag=1)
        prices(self.a, A, [100]*3 + [170]*6)
        self.a["scores"][:, 3:, AI[B]] = 60.
        changed = self.trace(settings=Settings(fixed=.5), lag=1)
        self.assertEqual(base[:3], changed[:3])
        self.assertEqual(base[3]["target"], changed[3]["target"])
        self.assertFalse(changed[3]["filled"])
        self.assertAlmostEqual(changed[3]["weight"], 1.7/2.7)
        self.assertEqual(changed[4]["holding"], B)

    def test_zero_band_ignores_zero_turnover(self):
        r = self.trace(settings=Settings(band=0.))
        self.assertEqual([t["filled"] for t in r], [True] + [False]*8)
        self.assertEqual(sum(t["turnover"] for t in r), 2.)

    def test_truncated_paths_do_not_change_any_preceding_decisions(self):
        dip(self.a, 1)
        prices(self.a, B, [100, 95, 93, 91, 89, 88, 99, 103, 102])
        for lag in (0, 1):
            r = self.trace(lag=lag)
            for n in (2, 5, 7):
                arrays = dict(features=self.a["features"][:n], scores=self.a["scores"][:, :n],
                              fear=self.a["fear"][:n])
                meta = dict(self.m, dates=self.m["dates"][:n])
                self.assertEqual(simulate(arrays, meta, self.c, lag=lag)["trace"], r[:n])


class ReplayTest(unittest.TestCase):
    def test_legacy_reproduces_oracle_and_v13_preserves_nav(self):
        arrays, meta, cfg = load_dataset()
        legacy = Settings(trigger="legacy", dip=False, fallback=False, trail=False)
        for lag in (0, 1):
            for fee in (.0001, .0011):
                ref = run_reference(arrays, meta, dict(cfg, lag=lag), "2014-01-02", fee=fee)
                old = simulate(arrays, meta, cfg, legacy, lag=lag, fee=fee)
                np.testing.assert_allclose(ref["returns"], old["returns"], rtol=0, atol=1e-12)
                for x, y in zip(ref["trace"], old["trace"]):
                    self.assertEqual((x["holding"], x["filled"], x["panic"], x["crash_requested"]),
                                     (y["holding"], y["filled"], y["panic"], y["crash"]))
            new = simulate(arrays, meta, cfg, lag=lag, fee=.0011)
            for row in new["trace"]:
                self.assertTrue(0. <= row["weight"] <= 1.)
                self.assertTrue(all(n >= 0. for n in row["units"].values()))
                self.assertAlmostEqual(row["nav"], row["pretrade"] - row["cost"])
                self.assertAlmostEqual(row["cost"], row["pretrade"] * row["turnover"] *
                                       (.0011 if row["date"] != new["dates"][0] else 0.))


if __name__ == "__main__":
    unittest.main()
