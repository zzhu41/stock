"""Compute historical and live market breadth using each asset's own observations."""
from datetime import date,timedelta
from collections import Counter,defaultdict
from functools import lru_cache
from signal_store import trading_day
from .storage import save_packed,dump,load

WINDOWS=(20,60,250,500)


@lru_cache(maxsize=16)
def prior_session(day):
    # Require last bar to be the preceding session, and compare QFQ end to
    # live ex-rights previous close. A mismatch requires an atomic rebase.
    check=date.fromisoformat(day)-timedelta(days=1)
    while trading_day(check.isoformat()) is False:
        check-=timedelta(days=1)
    return check.isoformat()


def fresh(day,old,prev):
    return old[0]==prior_session(day) and abs(old[2]-prev)<.00051


def summary(symbols,stocks,day):
    up=sum(v['price']>v['prev'] for v in stocks.values())
    down=sum(v['price']<v['prev'] for v in stocks.values())
    limits=[x for x in stocks.values() if x['hi'] and x['lo']]
    return dict(date=day,total=len(symbols),quoted=len(stocks),up=up,down=down,
                flat=len(stocks)-up-down,limit_eligible=len(limits),
                limit_up=sum(x['price']==x['hi'] for x in limits),
                limit_down=sum(x['price']==x['lo'] for x in limits))


def calculate(db,day,slot,symbols,stocks):
    data=summary(symbols,stocks,day)
    counts=defaultdict(Counter)
    pending,updates={},[]
    seen=set()
    roster=set(symbols)
    cached=0
    for sym,blob,basis in db.execute("SELECT symbol,payload,basis FROM bars"):
        if sym not in roster:
            continue
        cached+=1
        seen.add(sym)
        rows=load(blob)
        q=stocks.get(sym)
        eligible=False
        if q:
            if rows[-1][0]==day:
                if abs(rows[-1][2]-q['price'])<.00051:
                    eligible=True
                else:
                    pending[sym]='mark_mismatch'
            elif fresh(day,rows[-1],q['prev']) and all(q[k] for k in ('open','high','low')):
                rows=rows[-639:]+[[day,q['open'],q['price'],q['high'],q['low'],q['volume']]]
                eligible=True
                if slot=='close':
                    # Keep the staged batch compressed: 5,500 full histories as
                    # Python lists would otherwise use more than 1 GB of memory.
                    updates.append((sym,len(rows),basis,dump(rows)))
            else:
                pending[sym]='calendar_gap_or_adjustment'
        # Current report uses fresh marked members only. Historical reconstruction
        # is for diagnostics, never substituted for as-published reports.
        if not eligible and rows[-1][0]==day:
            rows=rows[:-1]
        prices=[row[2] for row in rows]
        for i in range(max(0,len(rows)-65),len(rows)):
            dt=rows[i][0]
            if dt>day:
                continue
            cnt=counts[dt]
            cnt['quoted']+=1
            if i:
                cnt['up']+=prices[i]>prices[i-1]
                cnt['down']+=prices[i]<prices[i-1]
            for n in WINDOWS:
                if i+1>=n:
                    cnt[n]+=1
                    cnt[-n]+=prices[i]*n>sum(prices[i+1-n:i+1])+1e-8
    for sym in set(stocks)-seen:
        pending[sym]='missing_history'
    with db:
        db.executemany('INSERT OR IGNORE INTO pending VALUES(?,?,?)',[(s,day,r) for s,r in pending.items()])
        for s,count,basis,packed in updates:
            db.execute('INSERT OR IGNORE INTO history_refresh SELECT symbol,fetched FROM bars WHERE symbol=?',(s,))
            save_packed(db,s,day,count,basis,packed,refreshed=False)
    data.update(cached=cached,rebase_pending=len(pending),updated=len(updates))
    today=counts[day]
    for n in WINDOWS:
        data['ma%d'%n]=dict(above=today[-n],eligible=today[n],ratio=today[-n]/today[n] if today[n] else None)
    past=[]
    for dt in sorted(counts)[-60:]:
        cnt=counts[dt]
        point=dict(date=dt,quoted=cnt['quoted'],up=cnt['up'],down=cnt['down'],basis='reconstructed')
        if dt==day:
            point.update(up=data['up'],down=data['down'],quoted=data['quoted'],basis=slot)
        for n in WINDOWS:
            point['ma%d'%n]=cnt[-n]/cnt[n] if cnt[n] else None
            point['eligible%d'%n]=cnt[n]
        past.append(point)
    return data,past
