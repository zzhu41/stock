"""Offline V13 evidence. Run python3.8 -B -m v13.study to rebuild results."""
from bisect import bisect_left, bisect_right
import csv
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path

import numpy as np

from v12.reference import run_reference
from v12_live.constants import FIRST_LIVE_DATE
from .data import load_dataset
from .diagnosis import diagnose
from .engine import START, Settings, simulate

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
R2 = Settings(trigger="legacy", dip=False, trail=False, fallback=False)
V13 = Settings()
SCENARIOS = (("close_1bp", 0, .0001), ("close_11bp", 0, .0011),
             ("lag1_1bp", 1, .0001), ("lag1_11bp", 1, .0011))
VARIANTS = {
    "r2": (R2, {}), "v13": (V13, {}),
    "r2_no_dip": (R2, dict(crash_mask=0)),
    "r2_no_panic": (R2, dict(panic=0.)),
    "r2_break_lock": (R2, dict(locked_panic_exit=1)),
    "r2_half_dip": (replace(R2, fixed_dip=.5), {}),
    "no_wait": (replace(V13, finish_window=False), {}),
    "no_failure": (replace(V13, fail_exit=False), {}),
    "no_profit": (replace(V13, take_profit=False), {}),
    "no_dip_management": (replace(V13, dip=False), {}),
    "no_trail": (replace(V13, trail=False), {}),
    "no_fallback": (replace(V13, fallback=False), {}),
    "old_trigger": (replace(V13, trigger="legacy"), {}),
    "scaled_trigger": (replace(V13, trigger="scaled"), {}),
    "budget_2": (replace(V13, budget=.02), {}),
    "budget_3": (replace(V13, budget=.03), {}),
}
BLOCKS = {"early": ("2014-01-02", "2017-12-31"),
          "middle": ("2018-01-01", "2020-12-31"),
          "late": ("2021-01-01", "2023-12-31")}
PERIODS = dict(BLOCKS, development=(START, "2023-12-31"),
               validation=("2024-01-01", "2025-12-31"), frozen=(START, "2026-09-24"))


def stats(path, start=None, end=None):
    dates = path["dates"]
    a, b = bisect_left(dates, start or dates[0]), bisect_right(dates, end or dates[-1])
    if b <= a:
        raise ValueError("No observations")
    r = path["returns"][a:b]
    nav = np.cumprod(1. + r)
    dd = nav / np.maximum.accumulate(np.r_[1., nav])[1:] - 1.
    rows = path["trace"][a:b]
    trades = path["trace"][max(1, a):b]
    # Weight at t earns t+1. The closing weight on the final date earns nothing here.
    weights = [t["weight"] for t in path["trace"][max(0, a-1):b-1]]
    measures = dict(start=dates[a], end=dates[b-1], sessions=b-a, total_return=float(nav[-1]-1),
                    max_dd=float(dd.min()), worst_day=float(r.min()),
                    mean_weight=float(np.mean(weights)) if weights else None,
                    switches=sum(t["switched"] for t in trades),
                    resizes=sum(t["filled"] and not t["switched"] for t in trades),
                    turnover=sum(t["turnover"] for t in trades),
                    dips=sum(t["switched"] and t["crash"] for t in rows),
                    blocked=sum(t["blocked"] for t in rows),
                    early_exits=sum(t["switched"] and t["reason"] == "dip_failure" for t in rows),
                    profit_trims=sum(t["filled"] and t["reason"] == "dip_profit" for t in rows),
                    trail_trades=sum(t["filled"] and t.get("trail", 1.) < 1 for t in rows))
    if len(r) >= 244:
        measures.update(cagr=float(nav[-1] ** (244. / len(r)) - 1.),
                        volatility=float(r.std() * np.sqrt(244.)),
                        sharpe=float(r.mean() / r.std() * np.sqrt(244.)) if r.std() else None)
    return measures


def gates(rows):
    """Apply the previous November study's rules. No reranking of ablations."""
    def pair(scenario, period):
        return tuple(rows[k][scenario][period] for k in ("v13", "r2"))
    new, old = pair("close_1bp", "development")
    common, validation = {}, {}
    for s in ("close_11bp", "lag1_11bp"):
        u, v = pair(s, "development")
        common[s+"_growth"] = u["cagr"] >= .95*v["cagr"]
        common[s+"_risk"] = u["max_dd"] >= v["max_dd"]-1e-12
        for block in BLOCKS:
            u, v = pair(s, block)
            common[s+"_"+block] = u["cagr"] >= v["cagr"]-.05
    for s in ("close_1bp", "close_11bp", "lag1_11bp"):
        u, v = pair(s, "validation")
        validation[s+"_growth"] = u["cagr"] >= v["cagr"]-.03
        validation[s+"_risk"] = u["max_dd"] >= v["max_dd"]-.02
    broad = new["cagr"] >= old["cagr"] and new["max_dd"] >= old["max_dd"]+.01
    efficiency = new["cagr"] >= .95*old["cagr"] and new["max_dd"] >= .90*old["max_dd"]
    return dict(common=common, validation=validation, broad=broad, efficiency=efficiency,
                passed=(broad or efficiency) and all(common.values()) and all(validation.values()))


def run_case(bundle, spec, changes, lag, fee, start, end):
    arrays, meta, config = bundle
    cfg = dict(config, **changes)
    path = simulate(arrays, meta, cfg, spec, start=start, end=end, lag=lag, fee=fee)
    if spec == R2:
        oracle = run_reference(arrays, meta, dict(cfg, lag=lag), start, end, fee)
        np.testing.assert_allclose(path["returns"], oracle["returns"], atol=2e-14, rtol=0.)
        for x, y in zip(path["trace"], oracle["trace"]):
            if (x["holding"], x["panic"], x["crash"]) != (y["holding"], y["panic"], y["crash_requested"]):
                raise AssertionError("R2 mismatch on " + x["date"])
    return path


def write_csv(name, rows):
    with (OUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)),
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def excess(path, base):
    """Concentration test on fixed paths, never a tradable exclusion rule."""
    delta = np.log1p(path["returns"]) - np.log1p(base["returns"])
    best = np.argsort(-delta)[:2]
    return dict(log_excess=float(delta.sum()), largest_dates=[path["dates"][i] for i in best],
                log_excess_without_best_two=float(delta.sum()-delta[best].sum()))


def evaluate():
    bundle = load_dataset(include_snapshot=True)
    _, meta, _ = bundle
    end = meta["completed_through"]
    rows, comparison, years, snapshot, daily = {}, [], [], {}, []
    for scenario, lag, fee in SCENARIOS:
        centers = {}
        for name, (spec, changes) in VARIANTS.items():
            path = run_case(bundle, spec, changes, lag, fee, START, end)
            cold = run_case(bundle, spec, changes, lag, fee, FIRST_LIVE_DATE, end)
            record = dict(full=stats(path), cold=stats(cold), development=stats(path, *PERIODS["development"]))
            if name in ("r2", "v13"):
                centers[name] = path, cold
                record.update({k: stats(path, *v) for k, v in PERIODS.items()})
                for year in range(2014, 2027):
                    year_stats = stats(path, f"{year}-01-01", f"{year}-12-31")
                    years.append(dict(model=name, scenario=scenario, year=year,
                                      **{k: v for k, v in year_stats.items()
                                         if k not in ("cagr", "volatility", "sharpe")}))
                if scenario == "close_1bp":
                    mixed = run_case(bundle, spec, changes, lag, fee, FIRST_LIVE_DATE, meta["provisional_date"])
                    np.testing.assert_array_equal(mixed["returns"][:-1], cold["returns"])
                    snapshot[name] = stats(mixed)
                    for t, move in zip(cold["trace"], cold["returns"]):
                        daily.append(dict(model=name, daily_return=move,
                                          **{k: v for k, v in t.items() if k not in ("units", "missing")}))
            rows.setdefault(name, {})[scenario] = record
        # Ex-post exposure-matched diagnostic. Never feed this number to V13.
        for i, period in enumerate(("full", "cold")):
            ratio = rows["v13"][scenario][period]["mean_weight"] / rows["r2"][scenario][period]["mean_weight"]
            spec = replace(R2, fixed=ratio, band=0.)
            control = run_case(bundle, spec, {}, lag, fee, (START, FIRST_LIVE_DATE)[i], end)
            same = stats(control)
            same["target_weight"] = ratio
            rows.setdefault("matched", {}).setdefault(scenario, {})[period] = same
            rows["v13"][scenario][period].update(excess(centers["v13"][i], centers["r2"][i]))
        print(scenario, "R2 reference verified", flush=True)
    for name, scenarios in rows.items():
        for scenario, periods in scenarios.items():
            for period, result in periods.items():
                comparison.append(dict(model=name, scenario=scenario, period=period,
                                       **{k: v for k, v in result.items() if k != "largest_dates"}))
    out = dict(completed=end, provisional=meta["provisional_date"], candidate=meta["candidate_id"],
               settings=asdict(V13), market_hashes=meta["source_sha256"],
               code_sha256={f: hashlib.sha256((HERE / f).read_bytes()).hexdigest()
                            for f in ("study.py", "policy.py", "engine.py", "data.py", "diagnosis.py", "PROTOCOL.md")},
               gates=gates(rows), diagnosis=diagnose(*bundle), mixed_snapshot=snapshot,
               clean_oos=False, deployed=False, results=rows)
    encoded = json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False)
    OUT.mkdir(exist_ok=True)
    write_csv("comparison.csv", comparison)
    write_csv("yearly.csv", years)
    write_csv("postrelease.csv", daily)
    (OUT / "summary.json").write_text(encoded+"\n", encoding="utf-8")
    print(json.dumps(out["gates"], indent=2))


if __name__ == "__main__":
    evaluate()
