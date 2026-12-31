"""Backfill up to one year of official SSE strategic ETF share counts."""
from decimal import Decimal
from datetime import timedelta
import time
from .storage import database,now
from .risk import shanghai,shenzhen,save
from v12_live.constants import ASSETS
from signal_store import trading_day


def fill_shenzhen(db,lookback=100):
    result={}
    for i in range(0,lookback,9):
        end=now().date()-timedelta(days=i)
        start=end-timedelta(days=8)
        known=db.execute("SELECT COUNT(*) FROM series WHERE series='shares159915' AND day>=? AND day<=?",
                         (start.isoformat(),end.isoformat())).fetchone()[0]
        if known>=6:
            continue
        time.sleep(.5)
        try:
            rows=shenzhen(end.isoformat(),8)
        except ValueError:
            continue
        result.update(rows)
        with db:
            save(db,'shares159915',rows,'SZSE')
    return len(result)


def fill(limit=60):
    if not 1<=limit<=250:
        raise ValueError('unsafe history size')
    wrote=failed=0
    with database() as db:
        when=now().date()
        for _ in range(365):
            when-=timedelta(days=1)
            day=when.isoformat()
            if trading_day(day) is not True:
                continue
            if db.execute("SELECT COUNT(*) FROM series WHERE series LIKE 'shares%' AND day=?",(day,)).fetchone()[0]>=9:
                continue
            if wrote>=limit or failed>=3:
                break
            try:
                time.sleep(.5)
                data=shanghai(day)
                with db:
                    count=0
                    for item in data:
                        if item['SEC_CODE'] in ASSETS and item['STAT_DATE']==day:
                            qty=int(Decimal(item['TOT_VOL'])*10000)
                            if qty>0:
                                save(db,'shares'+item['SEC_CODE'],{day:qty},'SSE')
                                count+=1
                    if not count:
                        raise ValueError('empty data')
                wrote+=1
            except Exception:
                failed+=1
        try:
            print('SZSE shares dates:',fill_shenzhen(db,min(145,limit*2)))
        except Exception as ex:
            print('SZSE missing',type(ex).__name__)
    print('SSE shares history dates:',wrote,'skipped:',failed)
    return wrote


if __name__=='__main__':
    fill()
