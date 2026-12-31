"""Check the private database and exported report offline without changing any state."""
import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3
from .storage import ROOT,load
from .breadth import WINDOWS
from .quotes import ETF


def verify(directory=ROOT,deep=False):
    report=json.loads((directory/'latest.json').read_text())
    db=sqlite3.connect('file:%s?mode=ro'%(directory/'market.sqlite'),uri=True,timeout=15)
    try:
        db.execute('BEGIN')
        day,slot=report['as_of'],report['slot']
        stamped=db.execute('SELECT data FROM reports WHERE day=? AND slot=?',(day,slot)).fetchone()
        if not stamped or load(stamped[0])!=report:
            raise ValueError('export is not the last database report')
        b=report['breadth']
        eligible={sym for sym in load(db.execute('SELECT symbols FROM membership WHERE day=?',
                                                (report['roster_date'],)).fetchone()[0])}
        if b['total']!=len(eligible) or b['quoted']!=b['up']+b['down']+b['flat']:
            raise ValueError('inconsistent breadth denominator')
        if b['limit_up']+b['limit_down']>b['limit_eligible'] or b['limit_eligible']>b['quoted']:
            raise ValueError('invalid price limit count')
        totals={}
        for n in WINDOWS:
            ma=b['ma%d'%n]
            if not 0<=ma['above']<=ma['eligible']<=b['quoted']:
                raise ValueError('missing or overcounted average')
            if ma['ratio']!=(ma['above']/ma['eligible'] if ma['eligible'] else None):
                raise ValueError('average ratio mismatch')
            totals[n]=ma['eligible']
        if set(report['etf'])-{s[2:] for s in ETF}:
            raise ValueError('unknown ETF')
        for q in report['etf'].values():
            if q['quote_at'][:10]!=day or q['iopv_trusted']:
                raise ValueError('invalid ETF reference')
        for v in report['risk'].values():
            if (v['date'] and v['date']>day) or (v['stale'] and v['value'] is not None):
                raise ValueError('invalid stale or future risk reference')
        stocks=db.execute('SELECT COUNT(*),SUM(n),MIN(end),MAX(end) FROM bars').fetchone()
        info=dict(day=day,slot=slot,stocks=stocks[0],rows=stocks[1],cached_range=stocks[2:],
                  quoted=b['quoted'],roster=len(eligible),ma_eligible=totals,etfs=len(report['etf']),
                  pending=db.execute('SELECT COUNT(*) FROM pending').fetchone()[0],
                  status=report['status'],issues=report['issues'])
        if deep:
            if db.execute("PRAGMA quick_check").fetchone()!=('ok',):
                raise ValueError('sqlite check failed')
            checked=0
            for symbol,n,end,blob in db.execute('SELECT symbol,n,end,payload FROM bars'):
                rows=load(blob)
                days=[r[0] for r in rows]
                if n!=len(rows) or days!=sorted(set(days)) or end!=days[-1] or date.fromisoformat(end)>date.today():
                    raise ValueError('daily bar audit failed: '+symbol)
                checked+=1
            info['deep_verified']=checked
        return info
    finally:
        db.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deep',action='store_true')
    args=parser.parse_args()
    print(json.dumps(verify(deep=args.deep),ensure_ascii=False))
