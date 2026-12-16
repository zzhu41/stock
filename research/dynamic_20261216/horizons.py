"""Post-screen diagnostics. Do not use these additional paths for selection.

Hold durations are protection periods. On expiry the ranking may keep the
same asset. Compare with both ordinary R2 entries and B4's sizing.
"""
from dataclasses import replace
from math import ceil, sqrt
import numpy as np

from .analysis import table, metrics, FEES
from .data import load
from .engine import START, FIRST_LIVE_DATE, Market, CLOCKS, decisions, replay, net, describe
from .policy import Dynamic, CASH, clip


def historical_losses(d):
    """90th percentile of declines from a 5-quote high; exclude today."""
    result = {}
    for code in d.assets:
        # .dd5 uses the ETF's own quotes and includes the current quote.
        dd = -d.features[:, d.asset_index[code], d.fields["dd5"]]
        own = np.flatnonzero(np.isfinite(dd))
        levels = np.full(len(dd), np.nan)
        if len(own) > 250:
            samples = np.lib.stride_tricks.sliding_window_view(dd[own], 251)
            levels[own[250:]] = np.quantile(samples[:, :-1], .90, axis=1)
        result[code] = levels
    return result


class Timed(Dynamic):
    def __init__(self, *args, mode, losses):
        super().__init__(*args)
        self.mode = mode
        self.losses = losses
        self.dip_entry = None

    def filled(self, account, code, price, details, day):
        super().filled(account, code, price, details, day)
        self.dip_entry = day if details["crash"] else None
        if self.dip_entry is None:
            return
        self.drop = max(.0,-details["mom5"])
        if self.mode == "shock_clock":
            # Number of sessions for half the absolute fall at sqrt(time) risk.
            length = ceil((.5*self.drop/max(self.entry_risk, 1.e-6))**2)
            account.lock_until = day + min(10,max(2,length))
        elif self.mode == "follow":
            account.lock_until = day + 10

    def decision(self, day, state):
        d = self.data
        s = day - self.config["lag"]
        # All exit conditions use the last available SIGNAL mark. Resuming the
        # normal selector does not force a sale, including when a quote is absent.
        if (self.dip_entry is not None and day < state.lock_until and s > self.dip_entry
                and d.informed(s, state.holding)):
            x = state.holding
            p = d.price(s,x)
            sigma = self.entry_risk
            age = day - self.dip_entry
            if self.mode == "barrier":
                if p/self.entry - 1. >= self.drop*.5 or p/self.entry - 1. <= -2*sigma:
                    state.lock_until = day
            if self.mode == "follow":
                peak = max(state.asset_peak, p)
                broken = (peak/self.entry - 1. >= sigma and p/peak - 1. <= -sigma)
                if broken or (age >= 5 and not (p > self.entry and d.value(s,x,"ma5") > 0)):
                    state.lock_until = day
        code, weights, info = super().decision(day,state)
        extra = [weights[0],weights[0]]
        if (code not in (None,CASH) and code==state.holding
                and info["reason"]=="trend" and info["peak_gain"] > 0):
            dd = info["drawdown"]
            if dd > 0:
                margin = self.losses[code][s]
                if np.isfinite(margin) and margin > 0:
                    extra[0] = clip(margin/dd,.1)
                # Give back at most half of the peak price gain as a soft
                # threshold in units of peak value, subject to a one-sigma floor.
                threshold = max(info["sigma"], .5*info["peak_gain"]/(1.+info["peak_gain"]))
                extra[1] = clip(threshold/dd,.1)
        return code, tuple([weights[0]]+extra), info


def study():
    market = Market(load())
    losses = historical_losses(market.d)
    output = []
    for mode in ("fixed", "shock_clock", "barrier", "follow"):
        for base in (0,4):
            for clock in CLOCKS:
                for start, period in ((START,"full"),(FIRST_LIVE_DATE,"release")):
                    def supply(*args):
                        return Timed(*args, mode=mode, losses=losses)
                    steps = decisions(market,clock,base,start=start,factory=supply)
                    for top,label in enumerate(("none","empirical","giveback")):
                        # Separate the effects of exit timing and ordinary risk.
                        if mode != "fixed" and top:
                            continue
                        path = replay(market,clock,steps,top)
                        if mode=="fixed" and not top:
                            old = decisions(market,clock,base,start=start)
                            previous = replay(market,clock,old)
                            for key in ("gross","turnover","weight","filled"):
                                np.testing.assert_array_equal(previous[key],path[key])
                        durations = []
                        for i,x in enumerate(steps):
                            if x.switched and x.info["crash"]:
                                for j in range(i+1,len(steps)):
                                    if not steps[j].info.get("protected") or steps[j].switched:
                                        durations.append(j-i)
                                        break
                        for bp in FEES:
                            output.append(dict(base=base,mode=mode,top=label,clock=clock,bp=bp,
                                period=period,protected_mean=float(np.mean(durations)) if durations else None,
                                **metrics(net(path,bp)),**describe(steps,path,top)))
    table("horizons.csv",output)


if __name__ == "__main__":
    study()
