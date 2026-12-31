"""Reprice frozen model paths. No client-supplied file names or code execution."""
import json
import math
from datetime import date
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "data/rsi_lab/backtest.json"
FROZEN = "2026-09-24"
MODELS = ("V14_cash","V14", "R2", "base_sqrt", "shock_sqrt", "strict_sqrt")
CLOCKS = ("close", "open", "lag")


def _date(s):
    if not isinstance(s, str) or date.fromisoformat(s).isoformat() != s:
        raise ValueError("日期格式不正确")
    return s


@lru_cache(maxsize=1)
def _load(path, mtime):
    source = json.loads(path.read_text(encoding="utf-8"))
    dates = source["dates"]
    if not dates or dates != sorted(set(dates)):
        raise ValueError("回放日期不完整")
    for d in dates:
        _date(d)
    return source


def _series(raw, model, clock, fee, indices):
    from v12_live.constants import ASSETS
    key = "v14" if model == "V14" and model not in raw["models"] else model
    columns = raw["models"][key][clock]
    dates = raw["dates"]
    if any(len(columns[k]) != len(dates) for k in ("gross","turnover","risk","position")):
        raise ValueError("路径长度不一致")
    nav = high = 1.0
    low = trades = cash = risk_sum = 0
    curve, annual, trades_list, returns = [], [], [], []
    year = None
    for i in indices:
        day, code = dates[i], columns["position"][i]
        if code not in ASSETS and code not in ("CNY", None, ""):
            raise ValueError("持仓代码异常")
        g,t,w = (float(columns[k][i]) for k in ("gross","turnover","risk"))
        if not (-1 < g < 10 and -1e-10 <= t <= 2.000001 and -1e-10 <= w <= 1.000001):
            raise ValueError("回放数值异常")
        if day[:4] != year:
            year, base = day[:4], nav
            annual.append([year, 0.0])
        r = (1+g)*(1-max(0,t)*fee*int(i>0))-1
        nav *= 1+r
        returns.append(r)
        high = max(high, nav)
        dd = nav/high-1
        low = min(low, dd)
        annual[-1][1] = nav/base-1
        risk_sum += w
        cash += int(code == "CNY")
        curve.append([day,nav,dd,code,w])
        if t > 1e-10:
            previous = columns["position"][i-1] if i else None
            trades += 1
            trades_list.append([day,previous,code,w,t,nav])
    n = len(returns)
    avg = sum(returns)/n
    vol = (sum((r-avg)**2 for r in returns)/n)**.5
    return dict(model=model, curve=curve, annual=annual, trades=trades_list,
                metrics=dict(total=nav-1, cagr=math.expm1(math.log(nav)*244/n) if n>=244 else None,
                             mdd=low, sharpe=avg/vol*math.sqrt(244) if vol and n>=244 else None,
                             risk=risk_sum/n, cash=cash, orders=trades, days=n))


def replay(qs, path=PATH):
    def param(key, fallback):
        return qs.get(key,[fallback])[0]
    model, comparison = param("model","V14_cash"), param("compare","R2")
    clock = param("clock","close")
    if model not in MODELS or clock not in CLOCKS or comparison not in MODELS+("none",):
        raise ValueError("版本或成交时点无效")
    bp = float(param("bp","1"))
    if not 0 <= bp <= 100:
        raise ValueError("请填写 0 至 100 的单边成本")
    raw = _load(path, path.stat().st_mtime_ns)
    dates = raw["dates"]
    start, end = _date(param("start",dates[0])), _date(param("end",FROZEN))
    ix = [i for i,d in enumerate(dates) if start <= d <= end]
    if not ix:
        raise ValueError("所选日期区间没有交易记录")
    main = _series(raw,model,clock,bp/10000.,ix)
    compare = None
    if comparison not in ("none",model):
        compare = _series(raw,comparison,clock,bp/10000.,ix)
        compare.pop("trades")
    return dict(main=main,compare=compare,start=dates[ix[0]],end=dates[ix[-1]],
                available=[dates[0],dates[-1]],clock=clock,bp=bp)
