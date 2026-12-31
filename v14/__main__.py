"""python3.8 -B -m v14 [--preview]"""
import argparse
import json
import sys
import signal_store as store
from .runtime import run, stamp, CheckError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true",help="仅按已提交指标预览目标，绝不记账")
    args = parser.parse_args()
    day = stamp().date().isoformat()
    if not args.preview and store.trading_day(day) is False:
        print(day,"休市，跳过影子账户")
        return 0
    try:
        view = run(args.preview)
    except CheckError as error:
        print(day,"V14 未推进",str(error),file=sys.stderr)
        return 1
    except Exception as error:
        print("V14 未推进",type(error).__name__,file=sys.stderr)
        return 1
    print(json.dumps(dict(date=view["date"],mode=view["mode"],summary={
        name:{k:row[k] for k in ("target","risk_weight","reason","nav")}
        for name,row in view['accounts'].items()}),ensure_ascii=False,allow_nan=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
