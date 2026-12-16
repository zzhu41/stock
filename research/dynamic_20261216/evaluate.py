"""Report out-of-period results without reselecting the diagnostic candidate."""
import hashlib
import json

import numpy as np

from . import analysis as an
from .data import load
from .engine import (CLOCKS, START, FIRST_LIVE_DATE, Market, decisions, describe, net, replay)
from .policy import NAMES
from .train import hashes
from .stability import assess


def selected():
    p = json.loads((an.OUT/"selection.json").read_text())
    if p["hashes"] != hashes():
        raise ValueError("Development inputs changed, rerun train first")
    return p


def verify_prefix(p, returns):
    for fold in p["folds"].values():
        for clock in CLOCKS:
            for bp in an.FEES:
                matrix = np.stack([returns[name,clock,bp][:fold["n"]] for name in NAMES])
                if hashlib.sha256(matrix.tobytes()).hexdigest() != fold["sha256"][f"{clock}_{bp}"]:
                    raise AssertionError("Path prefix changed")


def schedule(p, strict):
    rules = {}
    for year, f in p["folds"].items():
        chosen = "B0T0" if strict and not f["development_pass"] else f["chosen"]
        for shift in (1, 2):
            rules[str(int(year)+shift)] = chosen
    return rules


def rows_for(returns, dates, records, cold=False):
    for (name,clock,bp), r in returns.items():
        for label, pair in ({"release": (2026,2026)} if cold else an.PERIODS).items():
            sl = an.span(dates,*pair)
            fields = records[name,clock] if label in ("full","release") else {}
            yield dict(model=name,clock=clock,bp=bp,period=label,
                       start=dates[sl][0],end=dates[sl][-1],**an.metrics(r[sl]),**fields)


def daily(name, clock, steps, path, top, bp, period):
    r = net(path,bp)
    nav = np.cumprod(1.+r)
    dd = nav / np.maximum.accumulate(np.r_[1.,nav])[1:] - 1.
    for i, s in enumerate(steps):
        info = s.info
        cut = info["reason"] == "trend" and path["desired"][i] < 1.
        yield dict(model=name,clock=clock,bp=bp,period=period,date=s.date,signal_date=s.signal,
                   previous=s.previous,holding=s.holding,desired=path["desired"][i] if s.target else None,
                   risk_weight=path["weight"][i],filled=bool(path["filled"][i]),
                   blocked=bool(path["blocked"][i]),turnover=path["turnover"][i],
                   reason=("profit_protection" if cut else info["reason"]),
                   sigma=info.get("sigma"),peak_gain=info.get("peak_gain"),
                   from_peak=info.get("drawdown"),daily_return=r[i],nav=nav[i],drawdown=dd[i])


def additional(market, p, chosen, returns, records, cold, cold_rec):
    traces, sensitivities = [], []
    b, t = int(chosen[1]), int(chosen[3])
    for clock in CLOCKS:
        for strict, label in ((True, "walk_gate"), (False, "walk_force")):
            steps = decisions(market,clock,0,schedule=schedule(p,strict))
            path = replay(market,clock,steps,top=None)
            records[label,clock] = describe(steps,path,None)
            for bp in an.FEES:
                returns[label,clock,bp] = net(path,bp)
        for period, start, perf, rec in (("full", START, returns, records),
                                         ("release", FIRST_LIVE_DATE, cold, cold_rec)):
            base = decisions(market,clock,0,start)
            tested = decisions(market,clock,b,start)
            ratio = rec[chosen,clock]["exposure"]/rec["B0T0",clock]["exposure"]
            match = replay(market,clock,base,band=0.,fixed=min(1.,ratio))
            rec["matched",clock] = dict(describe(base,match,0), fixed_target=min(1.,ratio))
            for bp in an.FEES:
                perf["matched",clock,bp] = net(match,bp)
            for model,steps,top in ((chosen,tested,t),("B0T0",base,0)):
                path = replay(market,clock,steps,top)
                np.testing.assert_array_equal(net(path,1),perf[model,clock,1])
                if period == "release" or clock == "open":
                    traces.extend(daily(model,clock,steps,path,top,1,period))
            for scale,band in ((1.,.1),(.8,.1),(1.2,.1),(1.,.05),(1.,.15)):
                steps = tested if scale == 1 else decisions(market,clock,b,start,scale=scale)
                path = replay(market,clock,steps,t,band=band)
                for bp in (1,11):
                    sensitivities.append(dict(model=chosen,period=period,clock=clock,bp=bp,scale=scale,
                                              band=band,**an.metrics(net(path,bp)),**describe(steps,path,t)))
    an.table("daily.csv",traces)
    an.table("sensitivity.csv",sensitivities)


def evaluate():
    p = selected()
    chosen = p["chosen"]
    market = Market(load())
    dates, returns, records = an.sample(market,None)
    verify_prefix(p,returns)
    print("All four expanding prefixes identical",flush=True)
    cd, cold, cold_rec = an.sample(market,None,FIRST_LIVE_DATE)
    failed = an.veto(dates,returns,chosen)
    additional(market,p,chosen,returns,records,cold,cold_rec)
    rows = list(rows_for(returns,dates,records)) + list(rows_for(cold,cd,cold_rec,True))
    an.table("summary.csv",rows)
    annual = []
    for (name,clock,bp), r in returns.items():
        if name not in {chosen,"B0T0","V13","V13_old","walk_gate","walk_force","matched"}:
            continue
        for year in range(2014,2027):
            annual.append(dict(model=name,clock=clock,bp=bp,year=year,**an.metrics(r[an.span(dates,year,year)])))
    an.table("annual.csv",annual)
    # All paths share the same date axis, but clocks are never spliced.
    output = dict(names=NAMES,dates=dates,cold_dates=cd)
    for clock in CLOCKS:
        for bp in an.FEES:
            for label, data in (("full",returns), ("release",cold)):
                output[f"{label}_{clock}_{bp}"] = np.stack([data[n,clock,bp] for n in NAMES])
    np.savez_compressed(an.OUT/"paths.npz", **output)
    print("Full and release ledger simulations complete",flush=True)
    checks = {}
    for clock,bp in an.SCENARIOS:
        key = f"{clock}_{bp}"
        checks[key] = assess(output["full_"+key],NAMES,dates,chosen)
    an.save("stability.json",checks)
    an.save("verdict.json",dict(chosen=chosen,development_pass=p["development_pass"],
        validation_failures=failed,qualified=chosen in p["development_pass"] and not failed,
        prefix_audits=4*len(CLOCKS)*len(an.FEES)*len(NAMES),
        walk_gate=schedule(p,True),walk_force=schedule(p,False),
        universe="V12-R2 original 11",clean_oos=False,production_modified=False))
    print("Done",chosen,failed,flush=True)


if __name__ == "__main__":
    evaluate()
