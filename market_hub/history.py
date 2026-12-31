"""Resumable, rate-limited source refresh for the current A-share roster."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import bisect
import json
import requests
import math
import random
import time
import threading
from .storage import get,now,database,dump,load,save_bars,SYMBOL,ROOT
from signal_store import file_lock

SINA='https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.'
REFERER='https://finance.sina.com.cn/'
KLINE='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
THROTTLE=threading.Lock()
NEXT=[0.0]


def pace(delay):
    with THROTTLE:
        start=max(time.monotonic(),NEXT[0])
        NEXT[0]=start+delay
    time.sleep(max(0.,start-time.monotonic()))


def roster(day):
    count=int(get(SINA+'getHQNodeStockCount',params={'node':'hs_a'},referer=REFERER).json())
    if not 4000<=count<15000:
        raise ValueError('roster_count')
    def page(n):
        pace(.12)
        rows=get(SINA+'getHQNodeData',params=dict(page=n,num=80,sort='symbol',asc=1,node='hs_a'),
                 referer=REFERER).json()
        return [x['symbol'] for x in rows]
    with ThreadPoolExecutor(3) as pool:
        result=sorted({s for group in pool.map(page,range(1,(count+79)//80+1)) for s in group})
    if len(result)!=count or any(not SYMBOL.fullmatch(s) for s in result):
        raise ValueError('roster_consistency')
    return result


def members(db, refresh=False):
    day=now().date().isoformat()
    latest=db.execute("SELECT day,symbols FROM membership WHERE day<=? ORDER BY day DESC LIMIT 1",(day,)).fetchone()
    if refresh or not latest:
        try:
            symbols=roster(day)
            with db:
                db.execute("REPLACE INTO membership VALUES(?,?,?)",(day,now().isoformat(),dump(symbols)))
            return day,symbols
        except Exception:
            if not latest:
                raise
    return latest[0],load(latest[1])


def parse_bars(payload,symbol,day):
    data=payload['data'][symbol]
    key='qfqday' if data.get('qfqday') else 'day'
    result=[]
    for row in data.get(key,[]):
        when=date.fromisoformat(row[0]).isoformat()
        if when>day or (result and when<=result[-1][0]):
            raise ValueError('bar_dates')
        # Deep historical qfq bars can be negative after dividends. Keep their
        # signed values for research, never infer price-limit levels from qfq.
        values=list(map(float,row[1:6]))
        if len(values)!=5 or not all(map(math.isfinite,values)) or values[-1]<0:
            raise ValueError('bar_values')
        if values[-1]>0:
            result.append([when]+values)
    if not result or result[-1][2]<=0:
        raise ValueError('no_valid_data')
    return result,key


def fetch(symbol,day,delay):
    pace(delay)
    return parse_bars(get(KLINE,params={'param':symbol+',day,,,640,qfq'},timeout=7).json(),symbol,day)


def sina_rows(symbol):
    rows=get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData',
             referer=REFERER,params={'symbol':symbol,'scale':240,'ma':'no','datalen':640}).json()
    if not rows:
        raise ValueError('empty_daily')
    return rows


def sina_adjust(rows,factors,symbol,day):
    dates=sorted((date.fromisoformat(r['d']).isoformat(),float(r['f'])) for r in factors if r['d']<=day)
    if any(not math.isfinite(v) or v<=0 for d,v in dates):
        raise ValueError('invalid_factor')
    if dates and abs(dates[-1][1]-1)>1e-7:
        raise ValueError('unanchored_factor')
    values=[]
    for r in rows:
        t=r['day']
        idx=bisect.bisect_right(dates,(t,float('inf')))-1
        if dates and idx<0:
            continue
        factor=dates[idx][1] if dates else 1.
        values.append([t]+[float(r[k])/factor for k in ('open','close','high','low')]+[float(r['volume'])/100.])
    out,_=parse_bars({'data':{symbol:{'day':values}}},symbol,day)
    return out,'sina_qfq' if dates else 'sina_day'


def sina_fetch(symbol,day,delay):
    pace(delay)
    rows=sina_rows(symbol)
    body=get('https://finance.sina.com.cn/realstock/company/'+symbol+'/qfq.js',referer=REFERER).text
    raw=json.JSONDecoder().raw_decode(body[body.index('{'):])[0]
    if int(raw['total'])!=len(raw['data']):
        raise ValueError('factor_count')
    return sina_adjust(rows,raw['data'],symbol,day)


def backfill(limit=300,seconds=600):
    if not 1<=limit<=12000 or not 10<=seconds<=3600:
        raise ValueError('budget_bounds')
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    with file_lock(ROOT/'backfill.lock'),database() as db:
        started=now()
        if started.hour>=9 and (started.hour<15 or (started.hour==15 and started.minute<5)) and started.weekday()<5:
            raise ValueError('history refresh is post-close only')
        deadline=time.monotonic()+seconds
        day,syms=members(db,refresh=True)
        run_day=started.date().isoformat()
        pending={x[0] for x in db.execute("SELECT symbol FROM pending")}
        pending.update(r[0] for r in db.execute("SELECT symbol FROM bars WHERE symbol LIKE 'bj%' AND n=1 AND basis='day'"))
        dates={s:t for s,t in db.execute(
            "SELECT b.symbol,COALESCE(h.fetched,b.fetched) FROM bars b LEFT JOIN history_refresh h ON h.symbol=b.symbol")}
        # Deterministic permutation avoids a concentration of a single exchange
        # in partially filled caches. Sweep old cache rows to detect revisions.
        random.Random(20261231).shuffle(syms)
        candidates=sorted(syms,key=lambda s:(s not in pending,dates.get(s,'')))
        queue=[s for s in candidates if s in pending or s not in dates or dates[s][:10]<run_day][:limit]
        print('roster',day,len(syms),'bars',len(dates),'pending',len(pending),'requesting',len(queue),flush=True)
        success=fail=denied=0
        with ThreadPoolExecutor(4) as pool:
            for first in range(0,len(queue),20):
                if time.monotonic()>=deadline or denied or fail>max(12,success//4):
                    break
                group={pool.submit(sina_fetch,s,run_day,.17):s for s in queue[first:first+20]}
                received={}
                for f in as_completed(group):
                    symbol=group[f]
                    try:
                        rows,basis=f.result()
                    except Exception as ex:
                        fail+=1
                        if isinstance(ex,requests.HTTPError) and ex.response.status_code in (403,429):
                            denied+=1
                        if fail<=3:
                            print('skipped',symbol,type(ex).__name__, getattr(getattr(ex,'response',None),'status_code',None),flush=True)
                        continue
                    received[symbol]=(rows,basis)
                # Do not hold a write transaction while waiting for network I/O.
                with db:
                    for symbol,(rows,basis) in received.items():
                        current=db.execute('SELECT end FROM bars WHERE symbol=?',(symbol,)).fetchone()
                        if current and current[0]>rows[-1][0]:
                            fail+=1
                            continue
                        save_bars(db,symbol,rows,basis)
                        success+=1
                if first%200==0:
                    print('processed',success,'skipped',fail,flush=True)
        with db:
            db.execute('INSERT INTO runs(kind,started,finished,note) VALUES(?,?,?,?)',
                       ('backfill',started.isoformat(),now().isoformat(),'saved=%d,skipped=%d'%(success,fail)))
        print('saved',success,'skipped',fail,flush=True)
        return 1 if denied or fail>max(12,success//4) else 0
