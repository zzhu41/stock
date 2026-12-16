"""Read-only historical replay for any of the 72 cases or their controls."""
import argparse
from datetime import date
import json

from . import analysis as an
from .data import load, END
from .engine import Market, decisions, describe, net, replay, START, FIRST_LIVE_DATE
from .evaluate import daily
from .policy import NAMES


def main():
    parser = argparse.ArgumentParser(description="动态抄底与盈利保护模拟，默认次开单边11基点。")
    parser.add_argument("--model", choices=an.ALL, default="B4T6")
    parser.add_argument("--clock", choices=an.CLOCKS, default="open")
    parser.add_argument("--fee-bp", type=float, default=11.)
    parser.add_argument("--start", type=date.fromisoformat, default=FIRST_LIVE_DATE)
    parser.add_argument("--end", type=date.fromisoformat, default=END)
    parser.add_argument("--trades", action="store_true")
    arg = parser.parse_args()
    start, end = str(arg.start), str(arg.end)
    if not START <= start < end <= END or not 0 <= arg.fee_bp < 5000:
        parser.error("核对起止日期及单边基点费率")
    market = Market(load())
    if sum(start <= t <= end for t in market.dates) < 2:
        parser.error("区间内须有至少两个市场交易日")
    out = dict(clock=arg.clock, fee_bp=arg.fee_bp, research_only=True)
    for name in dict.fromkeys((an.R2_NAME,arg.model)):
        b,t = (int(name[1]),int(name[3])) if name in NAMES else (name,0)
        steps = decisions(market,arg.clock,b,start,end)
        path = replay(market,arg.clock,steps,t)
        out[name] = dict(start=steps[0].date,end=steps[-1].date,
                         **an.metrics(net(path,arg.fee_bp)),**describe(steps,path,t))
        if arg.trades:
            out[name]["trades"] = [x for x in daily(name,arg.clock,steps,path,t,arg.fee_bp,"custom")
                                   if x["blocked"] or x["filled"]]
    print(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
