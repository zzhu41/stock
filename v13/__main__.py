"""Read-only replay of V13 and the R2 benchmark."""
import argparse
from datetime import date
import json

from v12_live.constants import FIRST_LIVE_DATE
from .data import load_dataset
from .engine import START, simulate
from .study import R2, VARIANTS, stats


def replay(start=FIRST_LIVE_DATE, end=None, lag=0, fee_bp=1., local=False, snapshot=False, variant="v13"):
    arrays, meta, config = load_dataset(include_snapshot=snapshot, local=local)
    end = end or meta["dates"][-1]
    if start < START or end > meta["dates"][-1] or start > end:
        raise ValueError("日期范围应在 %s 至 %s 之间" % (START, meta["dates"][-1]))
    if snapshot and end != meta["provisional_date"]:
        raise ValueError("盘中估算必须包含最新快照日")
    result = dict(mode="research_only", local=local, order_submission=False,
                  completed_through=meta["completed_through"], snapshot=meta["provisional_date"],
                  lag_closes=lag, fee_bp=fee_bp)
    for name, (settings, changes) in (("v12_r2", (R2, {})), (variant, VARIANTS[variant])):
        path = simulate(arrays, meta, dict(config, **changes), settings,
                        start=start, end=end, lag=lag, fee=fee_bp / 10000.)
        last = dict(path["trace"][-1])
        del last["units"]
        result[name] = dict(metrics=stats(path), last_simulated_close_or_snapshot=last)
    return result


def main():
    parser = argparse.ArgumentParser(description="V13 与 V12-R2 只读模拟，默认从发布首日空仓开始")
    parser.add_argument("--start", type=date.fromisoformat, default=FIRST_LIVE_DATE)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--lag", type=int, choices=(0, 1), default=0, help="延迟收盘数")
    parser.add_argument("--fee-bp", type=float, default=1., help="单边费率，基点")
    parser.add_argument("--variant", choices=[k for k in VARIANTS if k != "r2"],
                        default="v13", help="与原版比较的研究方案，默认 v13")
    parser.add_argument("--local", action="store_true", help="用本机已完成行情代替研究快照")
    parser.add_argument("--snapshot", action="store_true", help="另加最后一天的盘中估值")
    args = parser.parse_args()
    try:
        output = replay(str(args.start), str(args.end) if args.end else None, args.lag,
                        args.fee_bp, args.local, args.snapshot, args.variant)
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
