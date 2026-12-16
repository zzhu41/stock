"""Offline checks for the three execution clocks and the shared B/T path."""
import unittest
from unittest.mock import patch

import numpy as np

from research.dynamic_20261216 import data, engine
from research.dynamic_20261216.engine import Market, decisions, net, replay
from research.dynamic_20261216.policy import TOP
from v10_deep.tests.test_native import A, B, AI, CASH, F, config, inputs, prices
from v12.reference import run_reference
from v12_live.constants import FIRST_LIVE_DATE
from v13.engine import simulate


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.a, self.m = inputs(9)
        self.c = config(crash_mask=5, min_hold=2, panic=0.)
        names = self.m["feature_names"]
        extra = [f for f in data.FIELDS if f not in names]
        self.open = self.a["features"][:, :, F["close"]].copy()
        self.anchor = self.open.copy()
        self.a["features"] = np.concatenate((self.a["features"],
                                             np.zeros((*self.open.shape, len(extra)))), axis=2)
        names.extend(extra)

    def market(self, n=9):
        """Materialize a prefix and independent execution and signal matrices."""
        arrays = dict(features=self.a["features"][:n].copy(), scores=self.a["scores"][:, :n].copy(),
                      fear=self.a["fear"][:n].copy())
        marks = self.open[:n].copy(), arrays["features"][:, :, F["close"]].copy(), self.anchor[:n].copy()
        meta = dict(self.m, dates=self.m["dates"][:n])
        with patch.object(engine, "prices", return_value=marks):
            return Market((arrays, meta, self.c))

    def set_feature(self, day, code, **values):
        for key, value in values.items():
            self.a["features"][day, AI[code], self.m["feature_names"].index(key)] = value

    def test_today_close_cannot_change_open_signal_or_turnover(self):
        base = self.market()
        original = decisions(base, "open", 4)
        old = replay(base, "open", original, top=2)
        prices(self.a, A, [100]*4 + [70]*5)
        self.a["scores"][:, 4:, AI[B]] = 100.
        changed = self.market()
        steps = decisions(changed, "open", 4)
        path = replay(changed, "open", steps, top=2)
        self.assertEqual(original[:5], steps[:5])
        np.testing.assert_array_equal(old["turnover"][:5], path["turnover"][:5])
        self.assertAlmostEqual(path["gross"][4], -.30)
        self.assertEqual(steps[4].holding, A)
        self.assertEqual(steps[5].holding, B)

    def test_cold_start_wait_and_prior_close_trade_band(self):
        prices(self.a, A, [100, 110] + [170]*7)
        prices(self.a, CASH, [100] + [101]*8)
        self.open[2:, AI[A]] = 160
        self.open[2:, AI[CASH]] = 101
        market = self.market()
        steps = decisions(market, "open", 0)
        path = replay(market, "open", steps, fixed=.5)
        self.assertIsNone(steps[0].signal)
        self.assertEqual(steps[1].signal, steps[0].date)
        self.assertEqual(path["filled"][:4].tolist(), [False, True, False, True])
        self.assertAlmostEqual(net(path, 11)[1], 1.055*(1 - .0022)-1)
        # Day 2's opening gap breaks the band but the prior close did not.
        self.assertAlmostEqual(path["weight"][2], 170/271)
        self.assertAlmostEqual(path["turnover"][3], 2*(160/261 - .5))
        self.assertAlmostEqual(path["weight"][3], 170/330)

    def test_missing_old_open_carries_position_and_retries(self):
        self.a["scores"][:, 2:, AI[B]] = 100.
        prices(self.a, A, [100]*3 + [np.nan] + [120]*5)
        self.open[3, AI[A]] = np.nan
        self.open[4, AI[A]] = 120.
        market = self.market()
        steps = decisions(market, "open", 0)
        path = replay(market, "open", steps, fixed=.5)
        self.assertTrue(path["blocked"][3])
        self.assertEqual(steps[3].holding, A)
        self.assertEqual(path["turnover"][3], 0.)
        self.assertAlmostEqual(path["gross"][3], 0.)
        self.assertEqual(steps[4].holding, B)
        self.assertAlmostEqual(path["gross"][4], .1)
        self.assertAlmostEqual(path["turnover"][4], 1.2/1.1)
        self.assertAlmostEqual(net(path, 11)[4], .1 - .0011*1.2)

    def test_missing_dip_target_never_starts_protection(self):
        self.set_feature(1, B, ma250=-.25, mom5=-.1)
        self.open[2, AI[B]] = np.nan
        market = self.market()
        steps = decisions(market, "open", 4)
        path = replay(market, "open", steps)
        self.assertTrue(steps[2].info["crash"])
        self.assertTrue(path["blocked"][2])
        self.assertFalse(steps[3].info["protected"])
        self.assertEqual(steps[3].holding, A)

    def test_missing_cash_rejects_shared_ledgers(self):
        self.open[2, AI[CASH]] = np.nan
        with self.assertRaisesRegex(ValueError, "cash"):
            decisions(self.market(), "open", 4)

    def test_open_basis_and_healthy_rotation_age(self):
        self.a["scores"][:, 1:, AI[B]] = 100.
        self.open[1, AI[A]] = 45.
        self.anchor[1, AI[A]] = 90.
        market = self.market()
        steps = decisions(market, "open", 0)
        self.assertEqual([s.holding for s in steps[:4]], [None, A, A, B])
        self.assertAlmostEqual(steps[2].info["move"], 100/90 - 1)
        self.assertAlmostEqual(steps[2].info["peak_gain"], 100/90 - 1)

    def test_failure_wait_and_schedule_change_respect_actual_entry(self):
        self.m["dates"] = ["2019-12-30", "2019-12-31"] + self.m["dates"][2:]
        self.set_feature(slice(None), B, ma250=-.25, mom5=-.1, ma500=0.)
        prices(self.a, B, [100, 100, 99, 98, 97, 96, 95, 94, 93])
        market = self.market()
        steps = decisions(market, "open", 0, schedule={"2019": "B4T1", "2020": "B0T2"})
        self.assertEqual(steps[1].weights[0], .5)
        self.assertEqual([s.holding for s in steps[:8]], [None, B, B, B, B, CASH, A, B])
        self.assertEqual(steps[5].info["reason"], "dip_failure")
        self.assertEqual([(s.rule, s.top) for s in steps[1:7]], [(4, 1)]*5 + [(0, 2)])
        self.assertEqual(replay(market, "open", steps, top=None)["desired"][5], 0.)

    def test_each_profit_cap_only_resizes_the_same_instrument(self):
        prices(self.a, A, [100, 120] + [110]*7)
        self.set_feature(1, A, ma500=.2, pct500=.95)
        self.set_feature(2, A, ma5=-.05, mom5=-.05, er5=-1., volume_pct=1.,
                         rsi14=95., breadth20=.1, vol5=.05)
        self.a["scores"][:, 3:, AI[B]] = 100.
        market = self.market()
        steps = decisions(market, "open", 0)
        self.assertEqual([s.holding for s in steps[:5]], [None, A, A, A, B])
        self.assertAlmostEqual(steps[3].info["peak_gain"], .20)
        self.assertAlmostEqual(steps[3].weights[2], 1.1*.02/(1-110/120))
        for top in TOP:
            with self.subTest(top=top):
                path = replay(market, "open", steps, top=top)
                self.assertEqual(path["filled"][3], top != 0)
                self.assertGreater(path["weight"][3], 0.)
                self.assertTrue(path["filled"][4])
                self.assertEqual(path["weight"][4], 1.)

    def test_truncated_market_and_active_dip(self):
        self.set_feature(1, B, ma250=-.25, mom5=-.1, ma500=-.01)
        prices(self.a, B, [100, 100, 99, 98, 105, 108, 109, 103, 102])
        full = self.market()
        for clock in engine.CLOCKS:
            steps = decisions(full, clock, 4)
            complete = replay(full, clock, steps, top=2)
            for length in (2, 4, 7):
                prefix = self.market(length)
                chosen = decisions(prefix, clock, 4)
                self.assertEqual(chosen, steps[:length])
                for key, vector in replay(prefix, clock, chosen, top=2).items():
                    if key == "fixed":  # a scalar sizing setting, never a dated observation
                        self.assertEqual(vector, complete[key])
                    else:
                        np.testing.assert_array_equal(vector, complete[key][:length])


class HistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = data.load()
        cls.market = Market(cls.bundle)

    def test_r2_and_v13_reproduce_both_legacy_clocks(self):
        arrays, meta, cfg = self.bundle
        for lag, clock in enumerate(("close", "lag")):
            for kind in (0, "V13"):
                steps = decisions(self.market, clock, kind)
                path = replay(self.market, clock, steps)
                for bp in (1, 11):
                    with self.subTest(lag=lag, kind=kind, bp=bp):
                        if kind == 0:
                            old = run_reference(arrays, meta, dict(cfg, lag=lag), engine.START, fee=bp/1e4)
                        else:
                            old = simulate(*self.bundle, lag=lag, fee=bp/1e4)
                            np.testing.assert_allclose(path["weight"], [r["weight"] for r in old["trace"]],
                                                       atol=1e-13, rtol=0.)
                        np.testing.assert_allclose(net(path, bp), old["returns"], rtol=0., atol=1e-13)
                        self.assertEqual([s.holding for s in steps], [r["holding"] for r in old["trace"]])

    def test_release_start_refuses_prior_signal(self):
        for clock in ("lag", "open"):
            steps = decisions(self.market, clock, 0, FIRST_LIVE_DATE)
            self.assertEqual(steps[0].info["reason"], "waiting")
            self.assertEqual(steps[1].signal, FIRST_LIVE_DATE)
            self.assertTrue(steps[1].switched)

    def test_independent_fee_inclusive_open_book(self):
        """Value actual units and deduct each fee before the intraday move."""
        market = self.market
        steps = decisions(market, "open", 4)
        path = replay(market, "open", steps, top=2)
        units, marks = {}, {}
        nav, weight = 1., 0.
        history = []
        for j, step in enumerate(steps):
            i = step.i
            for c in units:
                o = market.op.price(i, c)
                if np.isfinite(o):
                    marks[c] = o
            assets = {c: amount*marks[c] for c, amount in units.items()}
            before = sum(assets.values()) if assets else 1.
            target, w = step.target, step.weights[2]
            trade = target != step.previous or (w is not None and abs(weight - w) >= .10)
            new = {CASH: 1.} if target == CASH else {target: w, CASH: 1 - w}
            new = {c: q for c, q in new.items() if q > 0}
            required = units.keys() | new.keys()
            turnover = 0.
            if trade and all(np.isfinite(market.op.price(i, c)) for c in required):
                amount = sum(abs(before*new.get(c, 0.) - assets.get(c, 0.)) for c in required)
                if not units:
                    amount += before
                turnover = amount/before
                value = before - (amount*.0011 if j else 0.)
                units = {c: value*q/market.op.price(i, c) for c, q in new.items()}
                marks = {c: market.op.price(i, c) for c in units}
            self.assertAlmostEqual(turnover, path["turnover"][j], places=12)
            for c in units:
                close = market.eod.price(i, c)
                if np.isfinite(close):
                    marks[c] = close
            nav = sum(q*marks[c] for c, q in units.items()) if units else 1.
            weight = sum(q*marks[c] for c, q in units.items() if c != CASH) / nav
            self.assertAlmostEqual(path["weight"][j], weight, places=12)
            history.append(nav)
        np.testing.assert_allclose(np.cumprod(1. + net(path, 11)), history, atol=1e-12, rtol=1e-12)


if __name__ == "__main__":
    unittest.main()
