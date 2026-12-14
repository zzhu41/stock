"""Read-only V12-R2 post-release audit. Run `python3.8 -B -m v13.forward`.

Requires the local signal journal, dated cards and completed total-return cache.
Outputs aggregated virtual strategy statistics only. No network calls or writes.
"""
from datetime import date, timedelta
import json
import math
import re

from signal_store import SIGNALS, load_journal, read_json, trading_day
from v10_live.data import CACHE_DIR, _load_seed, _read_state
from v12_live.constants import BENCHMARK, CASH, FIRST_LIVE_DATE
from v12_live.ledger import SWITCH_COST, validate_state


def _cards(events):
    """Read the primary card only. Other strategy panels may have the same NAV."""
    reasons, warnings = {}, []
    previous = None
    for event in events:
        day, target = event["date"], event["to"]
        if (event["from"] != previous or event["fee_fraction"] !=
                (SWITCH_COST if previous and previous != target else 0)):
            raise ValueError("V12-R2 持仓或换仓费用不连续 " + day)
        text = (SIGNALS / (day + ".txt")).read_text(encoding="utf-8")
        header, _, body = text.partition("【影子 V12-R2】")
        primary = body.partition("【影子")[0]
        mark = "影子持仓: {} | 虚拟净值 {:.4f} ".format(target, event["nav"])
        line = next((s for s in primary.splitlines() if mark in s), "")
        action = "继续持有" if previous == target else "买入"
        if ("生成 " + day not in header or "数据截止: " + day not in primary
                or f"建议: {action} {target} " not in line):
            raise ValueError("V12-R2 日期、目标、动作或展示净值不一致 " + day)
        reasons[day] = line.rsplit(" | ", 1)[-1]
        if previous != target:
            premium = re.search(r"(?m)^\s*" + target + r" .*?溢价 ([+-]?[.\d]+)%.*勿追", header)
            if premium:
                warnings.append(dict(date=day, code=target, card_premium_pct=float(premium[1])))
        previous = target
    return reasons, warnings


def _performance(events):
    peak = events[0]
    worst = dd = 0.
    dates = None
    moves = []
    for prev, curr in zip(events, events[1:]):
        if curr["nav"] > peak["nav"]:
            peak = curr
        dd = curr["nav"] / peak["nav"] - 1
        if dd < worst:
            worst, dates = dd, [peak["date"], curr["date"]]
        moves.append((curr["nav"] / prev["nav"] - 1, curr["date"], curr["from"]))
    net = events[-1]["nav"] / events[0]["nav"]
    fees = math.prod(1 - e["fee_fraction"] for e in events)
    return dict(observations=len(events), intervals=len(moves), total_return=net-1,
                switches=sum(bool(e["fee_fraction"]) for e in events),
                fee_drag=net / fees - net, max_drawdown=worst,
                peak_trough_dates=dates, current_drawdown=dd,
                best_two=sorted(moves, reverse=True)[:2], worst_two=sorted(moves)[:2],
                return_if_best_two_flat=net / math.prod(1+m[0] for m in sorted(moves)[-2:])-1)


def _segments(events, reasons):
    # P&L on a switch day, including its fee, belongs to the exiting asset.
    starts = [i for i, e in enumerate(events) if e["from"] != e["to"]]
    segments = []
    for i, j in zip(starts, starts[1:] + [len(events)-1]):
        if i == j:
            continue  # today's new position has earned no returns yet
        a, b = events[i], events[j]
        path = [e["nav"] / a["nav"] for e in events[i:j+1]]
        reason = reasons[a["date"]]
        dip = re.match(r"抄底\(([^)]+)\)", reason)
        if "抄底" in reason and not dip:
            raise ValueError("无法识别入场原因 " + a["date"])
        segments.append(dict(start=a["date"], end=b["date"], code=a["to"],
                             closed=b["from"] != b["to"], intervals=j-i,
                             dip_channel=dip[1] if dip else None,
                             net_return=path[-1]-1, contribution=b["nav"]-a["nav"],
                             peak_return=max(path)-1, low_return=min(path)-1,
                             from_peak_to_end=path[-1]/max(path)-1))
    groups = {}
    for label, dip in (("dip", True), ("other", False)):
        rows = [r for r in segments if bool(r["dip_channel"]) == dip]
        groups[label] = dict(segments=len(rows), wins=sum(r["net_return"] > 0 for r in rows),
                             intervals=sum(r["intervals"] for r in rows),
                             compounded_return=math.prod(1+r["net_return"] for r in rows)-1,
                             contribution=sum(r["contribution"] for r in rows))
    return segments, groups


def _close_comparison(events, close_end):
    """Reprice recorded targets at completed TR closes, without reselecting."""
    state = _read_state(CACHE_DIR / "completed.json", _load_seed())
    cutoff = close_end or min(events[-1]["date"], state["last_completed"])
    sample = [e for e in events if e["date"] <= cutoff]
    dates = [e["date"] for e in sample]
    if (len(sample) < 2 or dates[-1] != cutoff or
            dates != [d for d in state["calendar"] if dates[0] <= d <= cutoff]):
        raise ValueError("前向记录与已完成收盘日历不一致")
    prices = {code: {r[0]: r[2] for r in asset["tr"]} for code, asset in state["assets"].items()}

    def growth(code, i, j):
        return prices[code][dates[j]] / prices[code][dates[i]]

    nav = 1.
    switches = []
    for i, event in enumerate(sample[1:], 1):
        old, new = event["from"], event["to"]
        nav *= growth(old, i-1, i) * (1-event["fee_fraction"])
        # Fixed forward window only for historical opportunity cost, never a signal.
        if old != new and i+5 < len(sample):
            switches.append(dict(date=dates[i], sold=old, bought=new,
                                 sold_return=growth(old, i, i+5)-1,
                                 bought_return=growth(new, i, i+5)-1))
    return dict(start=dates[0], end=dates[-1], marks_return=sample[-1]["nav"]-1,
                same_targets_at_close_return=nav-1,
                buy_hold_close_return={c: growth(c, 0, -1)-1 for c in (BENCHMARK, CASH)},
                five_close_gross_after_switch=switches)


def _watchdog(dates):
    path = SIGNALS / "watchdog.log"
    if not path.exists():
        return None
    lines = [s for s in path.read_text(encoding="utf-8").splitlines() if s[:10] in dates]

    def flagged(message):
        return sorted({s[:10] for s in lines if message in s})

    return dict(recorded_days=len(flagged("")), unconfirmed_delivery=flagged("发送回执未确认"),
                zero_dual_source_checks=flagged("双源已完成共同历史有效对比为0"))


def summary(asof=None, close_end=None):
    """Default to latest committed mark and latest common completed close.

    Pass asof='2026-12-14', close_end='2026-12-11' to pin the original study.
    All returns are fractions. Segment contributions add to total return.
    """
    journal = load_journal()
    if not journal or "shadow_v12_r2.json" not in journal.get("account_states", {}):
        raise ValueError("缺少 V12-R2 本机前向账本")
    states = journal["account_states"]
    account = states["shadow_v12_r2.json"]
    validate_state(account)
    end = asof or journal["date"]
    events = [e for e in account["events"] if e["date"] <= end]
    dates = [e["date"] for e in events]
    d = date.fromisoformat(FIRST_LIVE_DATE)
    expected = []
    while d.isoformat() <= end:
        trading = trading_day(d.isoformat())
        if trading is None:
            raise ValueError("缺少交易日历 " + d.isoformat())
        if trading:
            expected.append(d.isoformat())
        d += timedelta(days=1)
    if (not dates or dates[-1] != end or dates != expected or events[0]["nav"] != 1.
            or any(not math.isfinite(e["nav"]) or e["nav"] <= 0 for e in events)):
        raise ValueError("V12-R2 前向日期或起始净值异常")
    reasons, warnings = _cards(events)
    segments, groups = _segments(events, reasons)
    comparison = {}
    for name, state in states.items():
        path = [e for e in state["events"] if dates[0] <= e["date"] <= end]
        comparison[name] = dict(projection_matches=state == read_json(SIGNALS / name),
                                same_dates_targets_nav=len(path) == len(events) and all(
                                    a[k] == b[k] for a, b in zip(events, path) for k in ("date", "to", "nav")))
    return dict(start=dates[0], end=end, metrics=_performance(events),
                segments=segments, attribution=groups, accounts=comparison,
                matched_primary_cards=len(reasons), entry_premium_warnings=warnings,
                watchdog=_watchdog(set(dates)), close_comparison=_close_comparison(events, close_end))


if __name__ == "__main__":
    print(json.dumps(summary(), indent=2, ensure_ascii=False, allow_nan=False))
