"""Attribution and local perturbations of timing, outside the ranked family."""
from math import ceil, expm1
import numpy as np

from .analysis import metrics, table, FEES, span
from .data import load
from .engine import START, FIRST_LIVE_DATE, Market, CLOCKS, decisions, net, replay
from .horizons import Timed, historical_losses


class Fraction(Timed):
    def __init__(self,*args, fraction, losses):
        super().__init__(*args, mode="shock_clock", losses=losses)
        self.fraction = fraction

    def filled(self, account, code, price, details, day):
        super().filled(account, code, price, details, day)
        if details["crash"]:
            n = ceil((self.fraction*self.drop/max(self.entry_risk,1e-6))**2)
            account.lock_until = day + min(10,max(2,n))


def individual(market, clock, start, period):
    """Replace B4 by the otherwise identical unsized B2 in just one dip."""
    sized, ordinary = [decisions(market,clock,b,start) for b in (4,2)]
    assert [(s.date,s.holding) for s in sized] == [(s.date,s.holding) for s in ordinary]
    base = replay(market,clock,sized)
    gaps = {bp:np.log1p(net(base,bp)) for bp in FEES}
    # Turn on one episode at a time, in chronological order. Adjacent
    # switches can interact through the cash leg, so independent leave-one
    # returns are PAIRED diagnostics, not additive contributions.
    unsized = replay(market,clock,ordinary)
    previous = {bp:np.log1p(net(unsized,bp)) for bp in FEES}
    aggregate = dict.fromkeys(FEES,0.)
    for i, s in enumerate(sized):
        if not (s.info["crash"] and s.switched):
            continue
        end = i+1
        while end < len(sized) and sized[end].info.get("protected") and not sized[end].switched:
            end += 1
        counter = sized[:i] + ordinary[i:end] + sized[end:]
        alt = replay(market,clock,counter)
        upto = replay(market,clock,sized[:end]+ordinary[end:])
        lag = int(clock != "close")
        ma = market.d.value(s.i-lag,s.target,"ma500")
        out = dict(period=period,clock=clock,signal=s.signal,fill=s.date,asset=s.target,
                   bias500=ma if np.isfinite(ma) else None, sigma=s.info["sigma"],weight=s.weights[0])
        for bp in FEES:
            delta = float((gaps[bp]-np.log1p(net(alt,bp))).sum())
            out[f"nav_ratio_delta_{bp}"] = expm1(delta)
            logpath = np.log1p(net(upto,bp))
            increment = float((logpath-previous[bp]).sum())
            out[f"chronological_log_{bp}"] = increment
            aggregate[bp] += increment
            previous[bp] = logpath
        yield out
    for bp in FEES:
        # Checks that no fee or position interactions were attributed twice.
        np.testing.assert_allclose(aggregate[bp], (gaps[bp]-np.log1p(net(unsized,bp))).sum(),atol=1e-12)


def run():
    market = Market(load())
    losses = historical_losses(market.d)
    rows, events = [], []
    for clock in CLOCKS:
        for start,period in ((START,"full"),(FIRST_LIVE_DATE,"release")):
            events.extend(individual(market,clock,start,period))
            for fraction in (.4,.5,.6):
                def supply(*args):
                    return Fraction(*args,fraction=fraction,losses=losses)
                steps = decisions(market,clock,0,start=start,factory=supply)
                path = replay(market,clock,steps)
                dates = [s.date for s in steps]
                for bp in FEES:
                    r = net(path,bp)
                    for key, sl in [(period,slice(None))] + (
                            [("dev",span(dates,2014,2023)),("validation",span(dates,2024,2025)),
                             ("ytd",span(dates,2026,2026))] if period=="full" else []):
                        rows.append(dict(fraction=fraction,period=key,clock=clock,bp=bp,**metrics(r[sl])))
    table("timing_stress.csv",rows)
    table("sizing_events.csv",events)


if __name__=="__main__":
    run()
