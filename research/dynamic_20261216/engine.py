"""Shared instrument decisions and independent fixed-unit, two-leg ledgers.

Each T cap is strictly positive. T never changes the choice of risk ETF, its
entry date or its high. Cash must be tradable every day for this factorization.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import isfinite
import numpy as np

from v12.reference import CASH, DatedValues, Portfolio
from v12_live.constants import FIRST_LIVE_DATE
from v13.engine import START, Book, allocate
from .open_prices import prices
from .policy import Dynamic, TOP

CLOCKS = ("close", "open", "lag")


class Marks:
    def __init__(self, matrix, positions):
        self.matrix, self.positions = matrix, positions

    def price(self, day, code):
        return float(self.matrix[day, self.positions[code]])


class Market:
    def __init__(self, bundle):
        arrays, m, self.cfg = bundle
        self.dates = m["dates"]
        self.d = DatedValues(*bundle)
        self.tr = Marks(arrays["features"][:, :, self.d.fields["close"]], self.d.asset_index)
        self.op, self.eod, self.anchor = [Marks(x, self.d.asset_index) for x in prices(m)]

    def marks(self, clock):
        if clock not in CLOCKS:
            raise ValueError("unknown execution clock")
        return (self.op, self.eod, self.anchor) if clock == "open" else (self.tr, self.tr, self.tr)


@dataclass
class Step:
    i: int
    date: str
    signal: object
    previous: object
    holding: object
    target: object
    weights: tuple
    info: dict
    switched: bool
    blocked: bool
    rule: object
    top: int


def decisions(market, clock, bottom, start=START, end=None, schedule=None, scale=1., factory=Dynamic):
    """schedule changes at signal dates. Preserve an active dip through expiry."""
    dates = market.dates
    lag = int(clock != "close")
    lo, hi = bisect_left(dates, start), bisect_right(dates, end or dates[-1])
    if hi <= lo:
        raise ValueError("Empty dates")
    trade, close, anchor = market.marks(clock)
    state = Portfolio()
    model = factory(market.d, dict(market.cfg, lag=lag), bottom, scale)
    steps = []
    top = 0
    for i in range(lo, hi):
        old = state.holding
        if i > lo:
            state.age += 1
        s = i - lag
        if not all(isfinite(x.price(i, CASH)) and x.price(i, CASH) > 0 for x in (trade, close)):
            raise ValueError("Incompatible missing cash mark: " + dates[i])
        if s < 0 or (s < lo and start != START):
            steps.append(Step(i, dates[i], None, None, None, None, (None,)*len(TOP),
                              dict(reason="waiting", crash=False, panic=False), False, False, bottom, 0))
            continue
        if schedule and i >= state.lock_until:
            rule = schedule.get(dates[s][:4], "B0T0")
            model.choose_bottom(int(rule[1]))
            top = int(rule[3])
        target, ws, detail = model.decision(i, state)
        change = target is not None and target != old
        blocked = change and any(not isfinite(trade.price(i, c)) for c in (old, target) if c)
        switched = change and not blocked
        if switched:
            basis = anchor.price(i, target)
            if not isfinite(basis) or basis <= 0:
                raise ValueError("Missing comparable fill price")
            model.filled(state, target, basis, detail, i)
        steps.append(Step(i, dates[i], dates[s], old, state.holding, target, ws, detail,
                          switched, blocked, model.kind, top))
    return steps


def replay(market, clock, steps, top=0, band=.10, fixed=None):
    """Mark before trade and again at close. Weight drift drives the order band.
    Fees apply as a common NAV multiplier, so schedules are shared across fees.
    """
    if not 0 <= band < 1 or (fixed is not None and not 0 < fixed <= 1):
        raise ValueError("Invalid band or fixed exposure")
    trade, close, _ = market.marks(clock)
    book = Book()
    n = len(steps)
    # Prior close weights, execution costs and allocations must use distinct clocks.
    gross, turnover, weights, desired = np.zeros((4, n))
    filled, blocked = np.zeros((2, n), dtype=bool)
    for j, step in enumerate(steps):
        i = step.i
        prior = book.nav
        prev_weight = book.risk_weight()
        book.mark(trade, i)
        w = step.weights[step.top if top is None else top]
        if fixed is not None and w is not None and step.target != CASH:
            w = fixed
        desired[j] = np.nan if w is None else w
        observed = book.risk_weight() if clock == "close" else prev_weight
        change = step.target != step.previous
        if w is not None and (change or abs(w - observed) >= max(1e-12, band)):
            ok, turnover[j], _ = book.trade(trade, i, allocate(step.target, w), 0.)
            filled[j], blocked[j] = ok, not ok
        if (change and filled[j]) != step.switched or (change and blocked[j]) != step.blocked:
            raise AssertionError("Instrument path diverged")
        if clock == "open":
            book.mark(close, i)
        gross[j] = book.nav / prior - 1.
        weights[j] = book.risk_weight()
    if not (np.isfinite(gross).all() and np.min(gross) > -1. and
            np.min(weights) >= 0. and np.max(weights) <= 1. and np.max(turnover) <= 2.+1e-12):
        raise ArithmeticError("Invalid portfolio")
    return dict(gross=gross, turnover=turnover, weight=weights, desired=desired,
                filled=filled, blocked=blocked, fixed=fixed)


def net(path, bp):
    if not 0 <= bp < 5000:
        raise ValueError("Invalid fee")
    factors = 1. - path["turnover"] * (bp / 1e4)
    factors[0] = 1.
    return (1.+path["gross"]) * factors - 1.


def describe(steps, path, top):
    changes = np.array([s.switched for s in steps])
    dip = np.array([s.info["crash"] for s in steps])
    ordinary = np.array([s.info["reason"] == "trend" for s in steps])
    resizes = path["filled"] & ~changes
    return dict(switches=int(changes[1:].sum()), resizes=int(resizes.sum()),
                blocks=int(path["blocked"].sum()), turns=float(path["turnover"][1:].sum()),
                exposure=float(path["weight"][:-1].mean()), dips=int((dip & changes).sum()),
                failures=sum(s.switched and s.info["reason"]=="dip_failure" for s in steps),
                profit_trims=sum(bool(f) and s.info["reason"]=="dip_profit"
                                 for s, f in zip(steps, path["filled"])),
                top_cuts=0 if path["fixed"] is not None else int((resizes & ordinary & (path["desired"] < 1.)
                              & (path["desired"] < np.r_[0., path["weight"][:-1]])).sum()))
