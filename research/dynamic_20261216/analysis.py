"""Candidate-level accounting, development-only selection and historical veto."""
from bisect import bisect_left, bisect_right
import csv
import json
from pathlib import Path
import numpy as np

from .engine import CLOCKS, FIRST_LIVE_DATE, START, decisions, describe, net, replay
from .policy import BOTTOM, TOP, NAMES, CONTROLS

OUT = Path(__file__).resolve().parent / "results"
R2_NAME = NAMES[0]
ALL = NAMES + CONTROLS
SCENARIOS = (("close", 1), ("close", 11), ("open", 11), ("lag", 11))
FEES = (1, 11, 31)
BLOCKS = [(2014, 2017), (2018, 2020), (2021, 2023)]
PERIODS = dict(full=(2014, 2026), dev=(2014, 2023), validation=(2024, 2025),
               ytd=(2026, 2026), walk=(2018, 2025))
PERIODS.update({f"{a}_{b}": (a,b) for a,b in BLOCKS})


def save(name, obj):
    OUT.mkdir(exist_ok=True)
    (OUT/name).write_text(json.dumps(obj, allow_nan=False, indent=2, ensure_ascii=False)+"\n")


def table(name, rows):
    OUT.mkdir(exist_ok=True)
    with (OUT/name).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def span(dates, a, b):
    return slice(bisect_left(dates, str(a)), bisect_right(dates, str(b)+"-12-31"))


def metrics(r):
    v = np.cumprod(1. + r)
    mdd = 1. - min(v / np.maximum.accumulate(np.r_[1., v])[1:])
    ret = float(v[-1] - 1.)
    result = dict(days=len(r), total=ret, mdd=float(mdd), worst=float(min(r)),
                  es05=float(np.sort(r)[:int(np.ceil(.05*len(r)))].mean()))
    if len(r) >= 365:
        cagr = float(v[-1] ** (244./len(r))-1.)
        vol = float(np.std(r) * np.sqrt(244.))
        result.update(cagr=cagr, calmar=cagr/mdd if mdd else 0., vol=vol,
                      sharpe=float(r.mean()*244/vol) if vol else 0.)
    return result


def paths(market, clock, start=START, end=None, kinds=None):
    for kind in (tuple(BOTTOM)+CONTROLS if kinds is None else kinds):
        steps = decisions(market, clock, kind, start, end)
        for top in TOP if kind in BOTTOM else (0,):
            name = f"B{kind}T{top}" if kind in BOTTOM else kind
            yield name, steps, replay(market, clock, steps, top), top


def sample(market, end, start=START, kinds=None):
    returns, records = {}, {}
    for clock in CLOCKS:
        for name, steps, path, top in paths(market, clock, start, end, kinds):
            records[name,clock] = describe(steps, path, top)
            for bp in FEES:
                returns[name,clock,bp] = net(path,bp)
    return [s.date for s in steps], returns, records


def relative(candidate, baseline):
    return (candidate["calmar"] / baseline["calmar"] if baseline["calmar"] > 0
            else candidate["calmar"] - baseline["calmar"] + 1.)


def selection(dates, returns, records):
    """Uses only physical prefixes supplied by the caller."""
    end = int(dates[-1][:4])
    base = {k:metrics(returns[(R2_NAME,)+k]) for k in SCENARIOS}
    rows = []
    for name in NAMES:
        if name[1] == "0" or name[3] == "0":
            continue
        s = records[name,"close"]
        enough = s["dips"] >= 3 and s["top_cuts"] >= 3
        failures, ratios = [], []
        for clock, bp in SCENARIOS:
            r, b = returns[name,clock,bp], returns[R2_NAME,clock,bp]
            x, y = metrics(r), base[clock,bp]
            ratios.append(relative(x,y))
            if bp == 1:
                broad = x["cagr"] >= y["cagr"] and x["mdd"] <= y["mdd"]-.01
                risk = x["cagr"] >= .95*y["cagr"] and x["mdd"] <= .90*y["mdd"]
                if not (broad or risk):
                    failures.append("primary")
            else:
                if x["cagr"] < .95*y["cagr"]:
                    failures.append(clock+"_growth")
                if x["mdd"] > y["mdd"]+1e-12:
                    failures.append(clock+"_drawdown")
                for lo, hi in BLOCKS:
                    if hi <= end:
                        sl = span(dates,lo,hi)
                        if metrics(r[sl])["cagr"] < metrics(b[sl])["cagr"]-.05:
                            failures.append(clock+"_"+str(lo))
        rows.append(dict(name=name, eligible=enough, failures=failures,
                         worst=float(min(ratios)), mean=float(np.mean(ratios)), dips=s["dips"],
                         top_cuts=s["top_cuts"]))
    rows.sort(key=lambda x:(not x["eligible"], bool(x["failures"]), -x["worst"], -x["mean"], x["name"]))
    passed = [x["name"] for x in rows if x["eligible"] and not x["failures"]]
    diagnostic = rows[0]["name"] if rows[0]["eligible"] else R2_NAME
    return dict(end=dates[-1], chosen=diagnostic, development_pass=passed, ranking=rows)


def veto(dates, returns, chosen):
    sl = span(dates, 2024, 2025)
    failed = []
    for clock,bp in SCENARIOS:
        x, y = [metrics(returns[name,clock,bp][sl]) for name in (chosen,R2_NAME)]
        if x["cagr"] < y["cagr"]-.03:
            failed.append(clock+str(bp)+"_growth")
        if x["mdd"] > y["mdd"]+.02+1e-12:
            failed.append(clock+str(bp)+"_drawdown")
    return failed
