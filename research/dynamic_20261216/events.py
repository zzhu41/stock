"""Offline diagnostics on completed V12-R2 positions. Run as a module.

Build events only after the frozen oracle has finished. Each return interval
belongs to one position. A qualifying observation must precede the sale and
is counted at most once per position per test. Different tests can overlap.
"""

import csv
import json
import math
from pathlib import Path
from statistics import mean, median

from v12.reference import CASH, DatedValues, run_reference
from v12_live.constants import FIRST_LIVE_DATE


HERE = Path(__file__).resolve().parent
FEE = .0001


def _channel(data, cfg, i, code):
    mom = data.value(i, code, "mom5")
    gap = data.value(i, code, "ma250")
    deep = mom <= cfg["deep_mom"] and gap < -cfg["deep_below"]
    volume = (data.value(i, code, "volume_ratio") >= cfg["volume_ratio"]
              and mom <= cfg["relaxed_mom"] and gap < -cfg["volume_below"])
    if not deep and not volume:
        raise ValueError("Unclassified R2 dip")
    return "both" if deep and volume else "deep" if deep else "volume"


def _observe(data, trace, dates, code, start, end, dip):
    """First observable hit. Compute payoffs separately from the conditions."""
    p = [data.price(t, code) for t in range(start, end + 1)]
    if not all(map(math.isfinite, p)):
        raise ValueError("Incomplete position")
    hits = {}
    peak = p[0]
    for k, price in enumerate(p[1:], 1):
        i = start + k
        peak = max(peak, price)
        sigma = data.value(i, code, "vol20")  # R2 prior max(20, 60)
        if not math.isfinite(sigma) or sigma <= 0:
            raise ValueError("Missing decision risk")
        if dip:
            if i == end:
                continue
            if trace[i]["panic"]:
                hits.setdefault("shock", i)
            if (k >= 3 and p[k-3] > p[k-2] > p[k-1] > price
                    and price / p[0] - 1 < -sigma):
                hits.setdefault("slide", i)
            if peak / p[0] - 1 > math.sqrt(5) * sigma:
                hits.setdefault("rebound", i)
        elif peak > p[0] and 1 - price / peak >= sigma:
            # Also record first hits on the sale date to quantify late warnings.
            hits.setdefault("drawdown", i)

    events = []
    for kind, i in hits.items():
        if i == end:
            continue
        base = data.price(i, code)
        cash = data.price(i, CASH)
        next_return = data.price(i + 1, code) / base - 1
        remaining = p[-1] / base - 1
        excess = remaining - (data.price(end, CASH) / cash - 1)
        if not math.isfinite(excess):
            raise ValueError("Missing cash quote")
        events.append(dict(kind=kind, date=dates[i], mom5=data.value(i, code, "mom5"),
                           sessions_left=end-i, next_return=next_return,
                           remaining=remaining, excess=excess))
    return dict(first_return=p[1]/p[0]-1, gross=p[-1]/p[0]-1,
                peak=peak/p[0]-1, giveback=1-p[-1]/peak,
                late_drawdown=hits.get("drawdown") == end, events=events)


def _positions(arrays, meta, cfg, start, end):
    data = DatedValues(arrays, meta, cfg)
    dates = meta["dates"]
    result = run_reference(arrays, meta, cfg, start, end, fee=FEE)
    trace = dict(enumerate(result["trace"], dates.index(start)))
    starts = [i for i, r in trace.items() if r["filled"]]
    positions = []
    factor = 1.
    for i, j in zip(starts, starts[1:] + [max(trace)]):
        code = trace[i]["holding"]
        dip = trace[i]["crash_requested"]
        # Include the old instrument's last return on a switch. Reconcile
        # all intervals, even if the event study cannot use the full path.
        closed = i != starts[-1]
        channel = _channel(data, cfg, i, code) if dip else "ordinary"
        gross = data.price(j, code) / data.price(i, code) - 1
        factor *= (1 + gross) * (1 - 2*FEE if closed else 1.)
        row = dict(code=code, start=dates[i], end=dates[j], channel=channel, days=j-i,
                   closed=closed, gross=gross)
        if code == CASH:
            row["excluded"] = "cash"
        elif not closed:
            row["excluded"] = "open"
        elif not all(math.isfinite(data.price(t, code)) for t in range(i, j+1)):
            row["excluded"] = "gap"
        else:
            if dip and j != trace[i]["lock_until"]:
                raise ValueError("Dip interval differs from R2 protection window")
            row.update(_observe(data, trace, dates, code, i, j, dip))
        positions.append(row)
    if (not math.isclose(factor, result["summary"][0], rel_tol=1e-11)
            or sum(r["days"] for r in positions) != len(trace)-1):
        raise ValueError("Position intervals do not reconcile to R2")
    return positions


def _summarize(positions):
    valid = [p for p in positions if "excluded" not in p]
    ordinary = [p for p in valid if p["channel"] == "ordinary"]
    dip = [p for p in valid if p["channel"] != "ordinary"]
    events = [e for p in valid for e in p["events"]]

    def held(rows):
        if not rows:
            return dict(n=0)
        return dict(n=len(rows), wins=sum(p["gross"] > 1e-12 for p in rows),
                    first_mean=mean(p["first_return"] for p in rows),
                    mean=mean(p["gross"] for p in rows), median=median(p["gross"] for p in rows),
                    mean_peak=mean(p["peak"] for p in rows),
                    mean_giveback=mean(p["giveback"] for p in rows),
                    had_gain=sum(p["peak"] > 1e-12 for p in rows),
                    green_to_red=sum(p["peak"] > 1e-12 and p["gross"] < -1e-12 for p in rows))

    def after(rows):
        if not rows:
            return dict(n=0)
        return dict(n=len(rows), next_mean=mean(e["next_return"] for e in rows),
                    mean_days=mean(e["sessions_left"] for e in rows),
                    mean_to_exit=mean(e["remaining"] for e in rows),
                    beat_cash=sum(e["excess"] > 0 for e in rows),
                    mean_excess=mean(e["excess"] for e in rows),
                    median_excess=median(e["excess"] for e in rows))

    results = dict(positions=len(positions), exclusions=[p for p in positions if "excluded" in p],
                   ordinary=held(ordinary), dip=held(dip),
                   drawdown_only_on_exit=sum(p["late_drawdown"] for p in ordinary))
    for channel in ("deep", "volume", "both"):
        results[channel] = held([p for p in dip if p["channel"] == channel])
    for kind in ("shock", "slide", "rebound", "drawdown"):
        results[kind] = after([e for e in events if e["kind"] == kind])
    for key, positive in (("drawdown_mom5_positive", True), ("drawdown_mom5_nonpositive", False)):
        results[key] = after([e for e in events if e["kind"] == "drawdown"
                              and (e["mom5"] > 0) == positive])
    return results


def analyze(arrays, meta, cfg):
    if cfg["lag"] != 0 or cfg["crash_mask"] != 5 or cfg["crash_lock"] != 5 or cfg["locked_panic_exit"]:
        raise ValueError("Expected frozen V12-R2 at the close")
    periods = {}
    for key, start, end in (("history", "2014-01-02", meta["frozen_end"]),
                            ("recent", FIRST_LIVE_DATE, meta["completed_through"])):
        rows = _positions(arrays, meta, cfg, start, end)
        periods[key] = dict(start=start, end=end, stats=_summarize(rows), positions=rows)
    return periods


if __name__ == "__main__":
    from .data import load

    output = analyze(*load())
    summary = {key: {k: v for k, v in report.items() if k != "positions"}
               for key, report in output.items()}
    (HERE / "events.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    with (HERE / "events.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "period", "code", "start", "end", "channel", "days", "closed", "excluded",
            "first_return", "gross", "peak", "giveback", "late_drawdown", "kind", "date",
            "mom5", "sessions_left", "next_return", "remaining", "excess"])
        writer.writeheader()
        for key, report in output.items():
            for row in report["positions"]:
                position = {k: v for k, v in row.items() if k != "events"}
                for event in row.get("events") or [{}]:
                    writer.writerow(dict(period=key, **position, **event))
