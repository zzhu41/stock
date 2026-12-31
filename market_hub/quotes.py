"""Date-checked public prices; no estimated price limits or stale substitutions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math
import re
from .storage import get, now
from .history import pace
from v12_live.constants import ASSETS

QT = 'https://qt.gtimg.cn/q='
ETF = [('sz' if code.startswith('15') else 'sh')+code for code in ASSETS]


def num(fields,index):
    try:
        value=float(fields[index])
        if math.isfinite(value):
            return value
    except (IndexError,ValueError,TypeError):
        pass
    return None


def pos(fields,index):
    x=num(fields,index)
    return x if x is not None and x>0 else None


def quote(f,day,slot):
    if len(f)<49:
        return None
    stamp=datetime.strptime(f[30],'%Y%m%d%H%M%S')
    if stamp.date().isoformat()!=day or (slot=='close' and stamp.hour<15):
        return None
    if slot=='intraday' and not -5<=(now().replace(tzinfo=None)-stamp).total_seconds()<=180:
        return None
    p,prev,qty=pos(f,3),pos(f,4),pos(f,6)
    if not all((p,prev,qty)):
        return None
    hi,lo=pos(f,47),pos(f,48)
    if not (hi and lo and hi>prev>lo):
        hi=lo=None
    amount=pos(f[35].split('/'),2)
    return dict(stamp=stamp.isoformat(sep=' '),price=p,prev=prev,
                open=pos(f,5),high=pos(f,33),low=pos(f,34),volume=qty,
                amount=amount if amount else num(f,37)*1e4 if pos(f,37) else None,hi=hi,lo=lo)


def etf(f,q):
    price=q['price']
    bid,ask=pos(f,9),pos(f,19)
    mid=(bid+ask)/2 if bid and ask and ask>=bid else None
    spread=(ask-bid)*1e4/mid if mid else None
    iopv,prem=pos(f,78),num(f,77)
    # Require the vendor's reported premium to agree with the implied ratio.
    if iopv is None or prem is None or abs(price/iopv-1-prem/100)>.0002:
        iopv=None
    shares,cap=pos(f,72),pos(f,44)
    if not (shares and cap and abs(shares*price-cap*1e8)<max(1e6,cap*1e5)):
        shares=None
    return dict(price=price,quote_at=q['stamp'],bid=bid,ask=ask,bid_lots=pos(f,10),
                ask_lots=pos(f,20),spread_bp=spread,turnover_cny=q['amount'],volume_lots=q['volume'],
                depth_bid=[[pos(f,n),pos(f,n+1)] for n in range(9,19,2)],
                depth_ask=[[pos(f,n),pos(f,n+1)] for n in range(19,29,2)],
                shares=shares,shares_source='tencent_float' if shares else None,
                shares_date=None,shares_delta=None,shares_delta_from=None,
                iopv=iopv,iopv_at=None,iopv_premium=price/iopv-1 if iopv else None,iopv_trusted=False,
                nav=None,nav_date=None,premium=None)


def fields(symbols):
    raw=get(QT+','.join(symbols),timeout=5).content.decode('gbk',errors='replace')
    return {s:val.split('~') for s,val in re.findall(r'v_(\w+)="([^"]*)";',raw) if s in symbols}


def collect_quotes(symbols,day,slot):
    def page(chunk):
        pace(.12)
        result={}
        try:
            records=fields(chunk)
        except Exception:
            return result
        for code,f in records.items():
            try:
                row=quote(f,day,slot)
                if row and code[2:]==f[2]:
                    result[code]=row
            except (ValueError,IndexError):
                continue
        return result

    stocks={}
    with ThreadPoolExecutor(3) as pool:
        for part in pool.map(page,[symbols[i:i+90] for i in range(0,len(symbols),90)]):
            stocks.update(part)
    funds,fx={},{}
    try:
        values=fields(ETF+['whUSDCNY','whHKDCNY'])
    except Exception:
        values={}
    for s,f in values.items():
        try:
            if s.startswith('wh'):
                stamp=datetime.strptime(f[5],'%Y%m%d%H%M%S')
                if stamp.date().isoformat()==day and pos(f,3):
                    fx[s[2:].lower()]=dict(date=day,quote_at=stamp.isoformat(sep=' '),
                                            value=pos(f,3),source='tencent')
                continue
            q=quote(f,day,slot)
            if q and f[2]==s[2:]:
                funds[s[2:]]=etf(f,q)
        except (IndexError,ValueError):
            continue
    return stocks,funds,fx
