"""Close-to-close simulator for one risk ETF plus 511880 in TR units."""
from bisect import bisect_left, bisect_right
from math import isfinite

import numpy as np

from v12.reference import CASH, DatedValues, Portfolio
from .policy import Rotation, Settings

START = "2014-01-02"


def allocate(code, weight):
    if code == CASH:
        return {CASH: 1.}
    if not code or not 0 < weight <= 1:
        raise ValueError("Invalid risk allocation")
    return {code: weight, CASH: 1. - weight} if weight < 1 else {code: 1.}


class Book:
    """Value only units already owned. Every required leg must be tradable."""

    def __init__(self):
        self.units = {}
        self.marks = {}
        self.nav = 1.

    def mark(self, data, day):
        self.missing = []
        for code in self.units:
            price = data.price(day, code)
            if not isfinite(price):
                self.missing.append(code)
            elif price <= 0:
                raise ValueError("Invalid close")
            else:
                self.marks[code] = price
        if self.units:
            self.nav = sum(n * self.marks[c] for c, n in self.units.items())

    def risk_weight(self):
        if not self.units or self.units.keys() == {CASH}:
            return 0.
        return 1. - self.units.get(CASH, 0.) * self.marks.get(CASH, 0.) / self.nav

    def trade(self, data, day, desired, fee):
        """Legacy pre-fee approximation. No implicit daily rebalancing."""
        prices = {c: data.price(day, c) for c in desired}
        if self.missing or not all(map(isfinite, prices.values())):
            return False, 0., 0.
        if min(prices.values()) <= 0:
            raise ValueError("Nonpositive execution price")
        old = {c: n * self.marks[c] / self.nav for c, n in self.units.items()}
        turnover = sum(abs(desired.get(c, 0.) - old.get(c, 0.)) for c in sorted(old.keys() | desired.keys()))
        if not old:
            turnover += 1.  # legacy cash balance before the first allocation
        cost = self.nav * turnover * fee
        self.nav -= cost
        self.units = {c: self.nav * w / prices[c] for c, w in desired.items()}
        self.marks = prices
        return True, turnover, cost


def simulate(arrays, meta, config, settings=None, start=START, end=None, fee=.0001, lag=0):
    """Fixed model, cold start. Lag 1 uses a prior signal and current close."""
    if lag not in (0, 1) or not 0 <= fee < .5:
        raise ValueError("Unsupported fee or lag")
    dates = meta["dates"]
    lo = bisect_left(dates, start)
    hi = bisect_right(dates, end or dates[-1])
    if lo >= hi:
        raise ValueError("Empty evaluation window")
    spec = settings or Settings()
    cfg = dict(config, lag=lag)
    data = DatedValues(arrays, meta, cfg)
    model = Rotation(data, cfg, spec)
    state, book = Portfolio(), Book()
    trace, returns = [], []
    for day in range(lo, hi):
        prior = book.nav
        previous = state.holding
        if day > lo:
            state.age += 1
        # With a one-close delay even the no-trade band uses prior marks.
        if not lag:
            book.mark(data, day)
        target, weight, detail = model.decide(day, state)
        change = previous != target
        trade = weight is not None and (change or abs(weight - book.risk_weight()) >= max(spec.band, 1e-12))
        if lag:
            book.mark(data, day)
        pretrade = book.nav
        filled = False
        turnover = cost = 0.
        if trade:
            filled, turnover, cost = book.trade(data, day, allocate(target, weight), fee if day > lo else 0.)
            if filled and change:
                model.filled(state, target, book.marks[target], detail, day)
        if not isfinite(book.nav) or book.nav <= 0:
            raise ArithmeticError("Invalid NAV")
        returns.append(book.nav / prior - 1.)
        trace.append(dict(date=dates[day], signal_date=dates[day-lag] if day >= lag else None,
                          previous=previous, target=target, desired_weight=weight,
                          holding=state.holding, weight=book.risk_weight(), units=dict(book.units),
                          age=state.age, missing=book.missing, blocked=trade and not filled,
                          filled=filled, switched=filled and change, pretrade=pretrade,
                          turnover=turnover, cost=cost, nav=book.nav, **detail))
    return dict(dates=dates[lo:hi], returns=np.asarray(returns), trace=trace)
