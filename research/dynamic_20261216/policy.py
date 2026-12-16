"""Predefined dip and profit-protection rules. No execution or forward labels."""
from dataclasses import replace
from math import isfinite, sqrt

from v12.reference import CASH
from v13.policy import Rotation
from v13.study import R2, V13

BOTTOM = range(9)
TOP = range(8)
NAMES = tuple(f"B{b}T{t}" for b in BOTTOM for t in TOP)
CONTROLS = ("V13", "V13_old", "no_dip", "panic_exit", "half")
# R2 entry and ordinary selection, V13 failure exit only. Replace V13's
# conviction weight with a separate research weight after signal selection.
FAILURE = replace(R2, dip=True, take_profit=False)


def clip(x, low=0., high=1.):
    return min(high, max(low, x))


def dip_size(kind, d, s, code, sigma):
    if kind == 3:
        shock = clip(-d.value(s, code, "ret1") / (2*sigma))
        rank = d.value(s, code, "volume_pct")
        return .25 + .75 * (shock + (rank if isfinite(rank) else .5)) / 2
    if kind == 4:
        bias = d.value(s, code, "ma500")
        return clip(.5 - .5 * bias / (sqrt(20)*sigma), .25) if isfinite(bias) else 1.
    if kind == 5:
        descent = clip(-d.value(s, code, "er5"))
        shock = clip(-d.value(s, code, "ret1") / (2*sigma))
        return 1. - .75 * descent * (1. - shock)
    return 1.


def limits(info, d, s, code, heat, domestic, scale=1.):
    """Simultaneous T0..T7 caps. None changes which instrument is held."""
    levels = [1.] * len(TOP)
    sigma, drop = info["sigma"] * scale, info["drawdown"]
    mom5, ma5 = info["mom5"], d.value(s, code, "ma5")
    volume, ret = d.value(s, code, "volume_pct"), d.value(s, code, "ret1")
    if drop > 0:
        levels[1] = 2*sigma / drop
        if heat > 0 and mom5 <= 0:
            levels[2] = (3. - 2.*heat) * sigma / drop
        if info["mom20"] > 0 and mom5 < 0 and ma5 < 0:
            levels[3] = (2. + d.value(s, code, "er5")) * sigma / drop
        if d.value(s, code, "vol5") > sigma:
            levels[5] = sigma / d.value(s, code, "vol5")
    if d.value(s, code, "rsi14") > 70 and volume > .8:
        levels[4] = 1. - (d.value(s, code, "rsi14") - 70) / 30 * (volume - .8) / .2
    breadth = d.value(s, code, "breadth20")
    if domestic and mom5 < 0 and ma5 < 0 and breadth < .5:
        levels[6] = 2. * breadth
    if info["peak_gain"] > sqrt(5) * sigma and ma5 < 0 and ret < 0 and volume >= .8:
        levels[7] = sigma / (sigma - ret)
    return tuple(clip(x, .1) for x in levels)


class Dynamic(Rotation):
    def __init__(self, data, config, kind, scale=1.):
        if kind not in BOTTOM and kind not in CONTROLS:
            raise ValueError("Unknown model")
        if kind == "no_dip":
            config = dict(config, crash_mask=0)
        if kind == "panic_exit":
            config = dict(config, locked_panic_exit=1)
        settings = {"V13": V13, "V13_old": replace(V13, trigger="legacy"),
                    "half": replace(R2, fixed_dip=.5)}.get(kind, R2)
        self.sensitivity = scale
        super().__init__(data, config, settings)
        self.choose_bottom(kind)
        self.heat = self.recovery = 0.

    def choose_bottom(self, kind):
        self.kind = kind
        if kind in BOTTOM:
            self.settings = FAILURE if kind else R2

    def crash_candidate(self, day, execution_day, account, can_sell, ranked):
        if self.kind not in (6, 7, 8):
            return super().crash_candidate(day, execution_day, account, can_sell, ranked)
        if not can_sell:
            return None
        d, p = self.data, self.config
        for code in ranked:
            if (code == account.holding or code not in self.trade_pool
                    or self.failed == (code, execution_day)):
                continue
            rank = d.value(day, code, "pct250")
            ma = d.value(day, code, "ma250")
            fall = -d.value(day, code, "mom5")
            risk5 = sqrt(5.) * d.value(day, code, "vol20")
            if self.kind == 6 and isfinite(rank):
                high_volume = d.value(day, code, "volume_pct") >= .90
                hit = rank <= .05 and ma < 0 and fall >= risk5 * (1. if high_volume else 1.5)
            elif self.kind == 7:
                hit = (ma < 0 and fall > 0 and d.value(day, code, "ret1") >= 0
                       and d.value(day, code, "rsi14") <= 30
                       and -d.value(day, code, "dd20") >= 2*risk5)
            else:
                slow = d.value(day, code, "ma500")
                if self.kind == 8 and isfinite(slow):
                    ma = slow
                hit = ((fall >= -p["deep_mom"] and ma < -p["deep_below"]) or
                       (fall >= -p["relaxed_mom"] and ma < -p["volume_below"]
                        and d.value(day, code, "volume_ratio") >= p["volume_ratio"]))
            if hit:
                self.new_strength = 1.  # V13's sizing is bypassed for these rules.
                return code
        return None

    def filled(self, account, code, price, details, day):
        super().filled(account, code, price, details, day)
        self.low = price
        self.heat = self.recovery = 0.
        if details["crash"]:
            self.initial = details.get("initial", 1.)
            self.entry_risk = details["sigma"]

    def decision(self, day, state):
        code, w, info = super().decide(day, state)
        s = day - self.config["lag"]
        if self.kind in CONTROLS or code in (CASH, None) or w is None:
            return code, (w,)*len(TOP), info
        d = self.data
        if code == state.holding:
            if d.value(s, code, "ma500") > 0 and isfinite(d.value(s, code, "pct500")):
                self.heat = max(self.heat, d.value(s, code, "pct500"))
            self.low = min(self.low, d.price(s, code))
        if info["crash"]:
            w = dip_size(self.kind, d, s, code, info["sigma"])
            info["initial"] = w
        elif info["protected"]:
            bounce = (d.price(s, code) / self.low - 1.) / self.entry_risk
            self.recovery = max(self.recovery, clip(bounce))
            w = self.initial + (1. - self.initial) * self.recovery
            if self.kind >= 2 and info["peak_gain"] > 0:
                cap = sqrt(5.) * self.entry_risk * self.sensitivity / info["peak_gain"]
                if cap < w:
                    w = clip(cap, .1)
                    info["reason"] = "dip_profit"
        elif code == state.holding and info["peak_gain"] > 0:
            return code, limits(info, d, s, code, self.heat, code in self.stocks, self.sensitivity), info
        return code, (w,)*len(TOP), info
