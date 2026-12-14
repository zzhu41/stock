"""Reproduce V12-R2 decision counts at completed closes, offline.

Run python3.8 -B -m v13.diagnosis. Each period starts with a new account.
Only the event study looks forward, after run_reference has fixed all trades.
Its returns are gross changes in the selected ETF's total-return price, not
portfolio returns. No horizon crosses the period boundary or imputes a quote.
"""
import json
import math
from statistics import mean, median

from v12.reference import DatedValues, Policy, run_reference
from v12_live.constants import FIRST_LIVE_DATE


def _event_study(data, entries, last):
    def stats(values):
        return dict(observed=len(values), missing_or_incomplete=len(entries) - len(values),
                    wins=sum(x > 0 for x in values), mean=mean(values) if values else None,
                    median=median(values) if values else None)

    def forward_returns(horizon):
        for day, code in entries:
            if day + horizon <= last:
                end = data.price(day + horizon, code)
                if math.isfinite(end):
                    yield end / data.price(day, code) - 1.

    vols = [data.value(day, code, "vol20") for day, code in entries]
    return dict(entries=len(entries), prior_sigma_min=min(vols, default=None),
                prior_sigma_max=max(vols, default=None),
                day1=stats(list(forward_returns(1))), day5=stats(list(forward_returns(5))))


def _period(arrays, meta, config, start, end):
    result = run_reference(arrays, meta, config, start, end)
    data = DatedValues(arrays, meta, config)
    policy = Policy(data, config)
    first = meta["dates"].index(result["dates"][0])
    sessions = len(result["trace"])
    counts = dict(bear=0, protected=0, bear_protected=0, bear_regular=0, bear_fallback=0,
                  bear_fallback_nonpositive=0, nonpositive_retained_unprotected=0,
                  overheat_any=0, overheat_held=0, panic=0, panic_in_lock=0,
                  panic_into_dip=0, panic_into_nonpositive=0)
    entries = []
    old = None
    for i, row in enumerate(result["trace"], first):
        new = row["holding"]
        dip = row["filled"] and row["crash_requested"]
        # The entry decision counts towards protected exposure. Its panic, if
        # present, refers to the outgoing instrument and was not lock-blocked.
        protected = i < row["lock_until"]
        if dip:
            entries.append((i, new))
        counts["protected"] += protected
        usable = {c for c in policy.trade_pool if data.informed(i, c)}
        hot = {c for c in usable if data.value(i, c, "mom20") > config["overheat"]
               and data.value(i, c, "mom5") <= 0}
        counts["overheat_any"] += bool(hot)
        counts["overheat_held"] += old in hot
        weak = new in usable and data.value(i, new, "mom20") <= 0
        counts["nonpositive_retained_unprotected"] += int(not protected and old == new and weak)
        if row["panic"]:
            counts["panic"] += 1
            counts["panic_in_lock"] += int(protected and not dip)
            counts["panic_into_dip"] += int(dip)
            counts["panic_into_nonpositive"] += int(row["filled"] and weak)
        if not policy.regime.resolve(data, i, config, policy.stocks):
            counts["bear"] += 1
            # Classify by available ordinary entrants before rotation buffers,
            # assigning priority to a filled dip or an existing lock.
            pool = usable.intersection(policy.safe_pool) - hot
            if row["panic"]:
                pool.discard(old)
            floor = max(config["bull_entry"], config["bear_entry"])
            if protected:
                counts["bear_protected"] += 1
            elif any(data.value(i, c, "mom20") > floor for c in pool):
                counts["bear_regular"] += 1
            else:
                counts["bear_fallback"] += 1
                counts["bear_fallback_nonpositive"] += int(weak)
        old = new

    return dict(start=result["dates"][0], end=result["dates"][-1], sessions=sessions,
                days=counts, protected_share=counts["protected"] / sessions,
                dip_gross=_event_study(data, entries, first + sessions - 1))


def diagnose(arrays, meta, config):
    """Measure the frozen profile only. Ignore any provisional last quote."""
    if (config["lag"] or config["panic_cooldown"] or config["locked_panic_exit"]
            or config["regime"] != "ma" or (config["mom"], config["fast_mom"]) != (20, 5)):
        raise ValueError("Expected V12-R2 same-close decision rules")
    return dict(frozen=_period(arrays, meta, config, "2014-01-02", meta["frozen_end"]),
                postrelease=_period(arrays, meta, config, FIRST_LIVE_DATE, meta["completed_through"]))


if __name__ == "__main__":
    from .data import load_dataset

    print(json.dumps(diagnose(*load_dataset()), indent=2, allow_nan=False))
