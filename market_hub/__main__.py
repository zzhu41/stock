"""Run from the project root: python3.8 -B -m market_hub collect|backfill|nightly."""
import argparse
import json
import os
import sys
from .storage import ROOT,now,database,dump
from .history import members,backfill
from .quotes import collect_quotes
from .risk import references
from .breadth import calculate
from signal_store import trading_day,atomic_json,file_lock


def save_quotes(db,stocks,day,slot):
    names=('stamp','price','prev','open','high','low','volume','amount','hi','lo')
    with db:
        db.executemany('INSERT OR REPLACE INTO quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ((day,slot,sym)+tuple(q[k] for k in names) for sym,q in stocks.items()))


def collect():
    start=now()
    day=start.date().isoformat()
    if trading_day(day) is False:
        print('closed',day)
        return 0
    if start.hour<9 or (start.hour==15 and start.minute<5):
        raise ValueError('unsupported session')
    slot='close' if start.hour>=15 else 'intraday'
    ROOT.mkdir(exist_ok=True,parents=True,mode=0o700)
    with file_lock(ROOT/'collect.lock'),database() as db:
        d,universe=members(db)
        issues=[]
        if d!=day:
            d,universe=members(db,refresh=True)
        if d!=day:
            issues.append('成分名单截止 '+d)
        stocks,funds,fx=collect_quotes(universe,day,slot)
        if not stocks or len(stocks)<.8*len(universe):
            raise ValueError('incomplete stock snapshot')
        if len(stocks)<.97*len(universe):
            issues.append('有效报价不足名单的 97%')
        if len(funds)<11:
            issues.append('ETF 报价不全')
        if now().date()!=start.date() or (slot=='intraday' and now().hour>=15):
            raise ValueError('crossed session')
        save_quotes(db,stocks,day,slot)
        risk=references(db,day,slot,funds,fx,issues)
        breadth,history=calculate(db,day,slot,universe,stocks)
        if breadth['cached']<len(universe):
            issues.append('日线回填中，已存 %d / %d 只'%(breadth['cached'],len(universe)))
        if breadth['rebase_pending'] and breadth['cached']==len(universe):
            issues.append('%d 只日线待核对缺口或复权'%breadth['rebase_pending'])
        if trading_day(day) is None:
            issues.append('未核验交易日历')
        if now().date()!=start.date() or (slot=='intraday' and now().hour>=15):
            raise ValueError('report expired')
        # Publish only approved aggregate data and ETF records, never credentials,
        # primary account details or stock-level histories.
        generated=now().isoformat(timespec='seconds')
        report=dict(schema=1,as_of=day,generated_at=generated,started_at=start.isoformat(timespec='seconds'),
                    slot=slot,status='partial' if issues else 'ok',roster_date=d,
                    breadth=breadth,etf=funds,risk=risk,history=history,issues=issues,
                    coverage_ok=(d==day and breadth['ma20']['eligible']>=.95*len(universe)),
                    historical_basis='present_roster_reconstruction',
                    oldest_quote=min(q['stamp'] for q in stocks.values()),
                    latest_quote=max(q['stamp'] for q in stocks.values()))
        json.dumps(report,allow_nan=False)
        with db:
            db.execute("INSERT OR IGNORE INTO sealed_reports SELECT * FROM reports WHERE day=? AND slot=?",(day,slot))
            db.execute("INSERT OR IGNORE INTO sealed_reports VALUES(?,?,?,?)",(day,slot,generated,dump(report)))
            db.execute("REPLACE INTO reports VALUES(?,?,?,?)",(day,slot,generated,dump(report)))
            db.execute('INSERT INTO runs(kind,started,finished,note) VALUES(?,?,?,?)',
                       ('collect',start.isoformat(),generated,json.dumps(issues,ensure_ascii=False)))
        atomic_json(ROOT/'latest.json',report)
        print(json.dumps(dict(as_of=day,slot=slot,breadth=breadth,
                  etfs=len(funds),risk=risk,issues=issues),ensure_ascii=False))
        return 0


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('collect','backfill','nightly'))
    parser.add_argument('--limit',type=int,default=300)
    parser.add_argument('--seconds',type=int,default=300)
    args=parser.parse_args()
    fail=0
    if args.action=='nightly' and trading_day(now().date().isoformat()) is False:
        return 0
    if args.action!='collect':
        try:
            fail=backfill(args.limit,args.seconds)
        except BlockingIOError:
            print('backfill already running')
            fail=int(args.action!='nightly')
        except Exception as ex:
            print(now().isoformat(),'backfill failed:',type(ex).__name__,file=sys.stderr)
            fail=1
    if args.action!='backfill':
        try:
            return max(fail,collect())
        except Exception as ex:
            print(now().isoformat(),'collect failed:',type(ex).__name__,file=sys.stderr)
            return 1
    return fail


if __name__=='__main__':
    raise SystemExit(main())
