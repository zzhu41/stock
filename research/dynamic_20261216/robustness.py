"""Leave one tradable ETF out, always pairing with R2 on the same pool.

Run python3.8 -B -m research.dynamic_20261216.robustness. This is an ex-post
dependence check. The 510300 regime and original-universe market breadth stay
observable for every omission. Only the tradable ranking changes, so even the
hard-coded gold fallback and the dip scan cannot select the omitted fund.
"""
from copy import copy

from v12.reference import CASH, DatedValues
from v12_live.constants import ASSETS
from .analysis import metrics, table
from .data import load
from .engine import Market, decisions, describe, net, replay


class RestrictedRanking(DatedValues):
    def __init__(self, bundle, excluded):
        super().__init__(*bundle)
        if excluded not in ASSETS or excluded == CASH:
            raise ValueError("Expected one risk ETF")
        self.excluded = excluded

    def ranked(self, day):
        return [c for c in super().ranked(day) if c != self.excluded]


def paired(market, clock, bp, excluded):
    """Recompute both instrument schedules from inception after each omission."""
    for bottom, tops in ((0, (0,)), (4, (0, 6))):
        steps = decisions(market, clock, bottom)
        if any(excluded in (s.previous, s.target, s.holding) for s in steps):
            raise AssertionError("Excluded ETF was targeted or held: " + excluded)
        for top in tops:
            path = replay(market, clock, steps, top)
            result = metrics(net(path, bp))
            if bottom == 0:
                base = result
            yield dict(excluded=excluded, model=f"B{bottom}T{top}", clock=clock, bp=bp,
                       start=steps[0].date, end=steps[-1].date, **result,
                       cagr_minus_r2=result["cagr"] - base["cagr"],
                       mdd_minus_r2=result["mdd"] - base["mdd"],
                       calmar_minus_r2=result["calmar"] - base["calmar"],
                       **describe(steps, path, top))


def run():
    bundle = load()
    original = Market(bundle)
    rows = []
    for code in ASSETS:
        if code == CASH:
            continue
        market = copy(original)
        market.d = RestrictedRanking(bundle, code)
        for clock, bp in (("close", 1), ("open", 11)):
            rows.extend(paired(market, clock, bp, code))
    table("leave_one_out.csv", rows)
    print(len(rows), "paths verified, 510300 regime and market breadth unchanged")


if __name__ == "__main__":
    run()
