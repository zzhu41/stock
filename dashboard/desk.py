"""Whitelist only public strategy observations. Never open personal accounts or credentials."""
from datetime import date
import csv
import json
import math
from pathlib import Path
import re

from market_data import UNIVERSE
import signal_store as store
from v12_live.constants import ASSETS
from .replay import MODELS

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LAB = DATA / "rsi_lab"
RESEARCH = ROOT / "research/guard_20261231"
CODES = ASSETS + ("CNY",)
IDS = ("v14",)+MODELS[2:]


def load(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj,dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def number(value):
    if type(value) in (float,int) and math.isfinite(value):
        return value


def numbers(obj, keys):
    return {k:number(obj.get(k)) for k in keys.split()}


def text(value):
    if isinstance(value,str) and not re.search(
            r"(://|token|secret|webhook|password|signature|/root/|/tmp/|[a-zA-Z\d_\-]{40})",value,re.I):
        return value[:256]
    return None


def texts(values):
    return [text(x) for x in values[:20] if text(x)] if isinstance(values,list) else []


def strings(obj,keys):
    return {k:text(obj.get(k)) for k in keys.split()}


def flag(value):
    return value if isinstance(value,bool) else None


def code(value):
    return value if value in CODES else None


def project_market(item):
    breadth = item.get("breadth") or {}
    b = dict(date=text(breadth.get("date")),**numbers(breadth,"total quoted up down flat limit_up limit_down limit_eligible cached"))
    for field in ("ma20","ma60","ma250","ma500"):
        b[field] = numbers(breadth.get(field) or {},"above eligible ratio")
    etf,risk = {},{}
    for c in ASSETS:
        row = (item.get("etf") or {}).get(c) or {}
        etf[c] = dict(iopv_trusted=flag(row.get("iopv_trusted")),**numbers(row,"price bid ask bid_lots ask_lots spread_bp turnover_cny shares shares_delta nav premium iopv iopv_premium"),
                      **strings(row,"shares_date nav_date quote_at"))
    for name in ("vix","qvix","usdcny","hkdcny","if_basis"):
        row = (item.get("risk") or {}).get(name) or {}
        risk[name] = dict(stale=flag(row.get("stale")),date=text(row.get('date')),value=number(row.get("value")))
    return dict(coverage_ok=flag(item.get("coverage_ok")),**strings(item,"as_of generated_at status"),breadth=b,etf=etf,risk=risk,
                history=[dict(date=text(x.get("date")),**numbers(x,"up down ma20 ma60 ma250 ma500"))
                         for x in (item.get("history") or [])[-500:] if isinstance(x,dict)],
                issues=texts(item.get("issues")))


def project_strategy(source):
    mode = source.get("mode")
    if mode not in ("forward","preview"):
        return {}
    accounts = {}
    for k in IDS:
        a = source.get("accounts",{}).get(k)
        if not isinstance(a,dict):
            continue
        weights = {c:number(w) for c,w in (a.get("weights") or {}).items() if code(c) and number(w) is not None}
        result = dict(**strings(a,"name reason action premium_status"), target=code(a.get('target')),intended=code(a.get("intended")),
                      weights=weights,risk_weight=number(a.get("risk_weight")),locked=flag(a.get("locked")),lock_remaining=number(a.get("lock_remaining")),desired_risk=number(a.get("desired_risk")),events=[])
        if mode=="forward":
            result.update(numbers(a,"nav drawdown max_drawdown last_return orders"))
            result['start_date'] = text(a.get('start_date'))
            result['events'] = [dict(date=text(e.get('date')),target=code(e.get('target')),
                                **numbers(e,"risk_weight nav ret turnover"),reason=text(e.get("reason")))
                                for e in (a.get("events") or [])[-4000:] if isinstance(e,dict)]
        accounts[k] = result
    m = source.get("market") or {}
    market = dict(**numbers(m,"bench_ma180 domestic weak alternatives"),shock=flag(m.get("shock")),
                  valid=flag(m.get("valid")),shock_veto=flag(m.get("shock_veto")),strict_veto=flag(m.get("strict_veto")))
    leaders = m.get("leaders") or []
    market["leaders"] = [x for x in (leaders.split(',') if isinstance(leaders,str) else leaders) if code(x)]
    return dict(mode=mode,**strings(source,"date published_at quote_time"),accounts=accounts,market=market)


def strategy():
    from v14.runtime import public_view
    return project_strategy(public_view() or {})


def indicators():
    folder = LAB/"daily"
    files = sorted(folder.glob("????-??-??.json"))
    today = store.now_local().date().isoformat()
    valid = [p for p in files if p.stem<=today]
    if not valid:
        return {}
    obj = load(valid[-1])
    if obj.get("date")!=valid[-1].stem or obj.get("checksum")!=store.record_digest(obj):
        return {}
    assets = {}
    for c in ASSETS:
        row = obj['assets'][c]
        assets[c] = dict(**numbers(row,"mom5 mom20 mom60 ma5 ma20 ma180 ma250 ma500 vol20 score volume_ratio ret1 raw_price"),
                        timestamp=text(row.get("timestamp")),
                        premium=dict(**numbers(row.get("premium") or {},"card_price published_nav spread"),
                                     reference_date=text((row.get("premium") or {}).get('reference_date'))))
    quality = obj.get("quality") or {}
    return dict(date=obj["date"],assets=assets,quote_skew_seconds=number(quality.get("quote_skew_seconds")),
                gaps=texts(quality.get("prior_missing_signals")))


def research(item):
    h,r = item.get("health") or {},item.get("research") or {}
    rows = [strings(row,"name status reason") for row in (r.get("challengers") or [])[:100] if isinstance(row,dict)]
    clock = ("14:50","14:51","14:55","15:05")
    return dict(as_of=text(item.get('as_of')),health=dict(status=text(h.get("status")),
                issues=texts(h.get("issues")), coverage={k:number((h.get('coverage') or {}).get(k)) for k in clock},
                **numbers(h,"scored cards")),research=dict(as_of=text(r.get("as_of")),registered=number(r.get("registered")),
                challengers=rows,weekly=texts(r.get("weekly")),monthly=texts(r.get("monthly")),
                auto_promote=flag(r.get('auto_promote'))))


def experiments():
    with (RESEARCH/"registry.csv").open(encoding="utf8") as file:
        return [dict(**strings(row,"name failures gate"),
                     **{k:number(float(row[k])) for k in ("close1_growth","close1_drawdown","close11_growth",
                        "close11_drawdown","open11_growth","open11_drawdown","lag11_growth","lag11_drawdown")})
                for row in csv.DictReader(file)][:500]


def snapshot():
    payload = dict(today=store.now_local().date().isoformat(),names={k:UNIVERSE[k][0] for k in ASSETS},missing=[])
    payload['names']['CNY'] = '空仓 · 现金'
    for key,read in (("strategy",strategy),("indicators",indicators),("experiments",experiments),
                     ("hub",lambda: project_market(load(DATA/"market_hub/latest.json"))),
                     ("lab",lambda: research(load(LAB/"public.json")))):
        try:
            result = read()
            if not result or (key in ('hub','lab') and not result.get('as_of')):
                payload['missing'].append(key)
            payload[key] = result
        except Exception:
            # Independent cards fail closed. Never include paths/traces from a failed provider.
            payload['missing'].append(key)
            payload[key] = [] if key=='experiments' else {}
    return payload
