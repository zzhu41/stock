"""Provenance-aware reference series. Never use hindsight NAV as an executable price."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,date,timedelta
from decimal import Decimal
import csv
import io
import json
import math
from .storage import get,now,PROJECT
from .history import sina_rows,REFERER
from .szse import fetch as shenzhen
from signal_store import trading_day

NAV_URL='https://api.fund.eastmoney.com/f10/lsjz'
SSE_URL='https://query.sse.com.cn/commonQuery.do'
VIX_URL='https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv'
QVIX_URL='https://1.optbbs.com/d/csv/d/k.csv'
IF_URL='https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_/InnerFuturesNewService.getDailyKLine?symbol=IF0'


def values(rows,fmt,limit):
    result={}
    for row in rows:
        try:
            day=datetime.strptime(row[0].strip(),fmt).date().isoformat()
            x=float(row[1])
        except (IndexError,ValueError,AttributeError,TypeError):
            continue
        if day<=limit and math.isfinite(x) and x>0:
            result[day]=x
    if not result:
        raise ValueError('no usable observations')
    return result


def csv_index(url,fmt,limit):
    raw=get(url,tries=1,timeout=12).content.decode('gbk' if url==QVIX_URL else 'utf-8-sig',errors='ignore')
    rows=csv.reader(io.StringIO(raw))
    return values(((r[0],r[4]) for r in rows if len(r)>4),fmt,limit)


def futures(day):
    body=get(IF_URL,referer='https://finance.sina.com.cn/').text
    raw=json.loads(body[body.index('['):body.rindex(']')+1])
    prices=values(((r['d'],r['c']) for r in raw),'%Y-%m-%d',day)
    bars=sina_rows('sh000300')
    # Use the same observation date, never pair a live future with yesterday's close.
    basis={r['day']:prices[r['day']]/float(r['close'])-1 for r in bars if r['day'] in prices and float(r['close'])>0}
    if not basis:
        raise ValueError('no futures match')
    return basis


def nav(code,day):
    rows=get(NAV_URL,params=dict(fundCode=code,pageIndex=1,pageSize=180),
             referer='https://fund.eastmoney.com/').json()['Data']['LSJZList']
    return values(((r['FSRQ'],r['DWJZ']) for r in rows),'%Y-%m-%d',day)


def shanghai(day=None):
    return get(SSE_URL,referer='https://www.sse.com.cn/',params={
        'isPagination':'true', 'sqlId':'COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L',
        'pageHelp.pageSize':2000,'pageHelp.pageNo':1, 'STAT_DATE':day}).json()['pageHelp']['data']


def fx_history(code,day):
    url='https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_/NewForexService.getDayKLine'
    raw=get(url,params={'symbol':'fx_s'+code},referer=REFERER).text
    points=raw[raw.index('("')+2:raw.rindex('")')].split('|')
    parsed=[r.split(',') for r in points]
    usable=values(((r[0],r[4]) for r in parsed if len(r)>=5),'%Y-%m-%d',day)
    return {k:v for k,v in usable.items() if k>='2014-01-01'}


def save(db,key,series,source):
    retrieved=now().isoformat()
    db.executemany('REPLACE INTO series VALUES(?,?,?,?,?)',
        [(key,day,value,source,retrieved) for day,value in series.items()])


def latest(db,key,cutoff):
    row=db.execute('SELECT day,value,source FROM series WHERE series=? AND day<=? ORDER BY day DESC LIMIT 1',
                   (key,cutoff)).fetchone()
    if row:
        return dict(date=row[0],value=row[1],source=row[2])
    return dict(date=None,value=None,source=None)


def previous(day):
    x=date.fromisoformat(day)-timedelta(days=1)
    while trading_day(x.isoformat()) is False:
        x-=timedelta(days=1)
    return x.isoformat()


def references(db,day,slot,funds,fx,issues):
    prior=previous(day)
    cutoff=day if slot=='close' else prior
    yesterday=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
    for name,file in [('qvix','qvix50.csv'),('usdcny','whUSDCNY.csv')]:
        if db.execute('SELECT 1 FROM series WHERE series=? LIMIT 1',(name,)).fetchone() is None:
            try:
                with (PROJECT/'data'/file).open() as fh:
                    points=values(csv.reader(fh),'%Y-%m-%d',cutoff)
                with db:
                    save(db,name,points,'local')
            except (OSError,ValueError):
                pass
    work={
        'vix': ('CBOE',csv_index,(VIX_URL,'%m/%d/%Y',yesterday)),
        'qvix': ('optbbs-50ETF',csv_index,(QVIX_URL,'%Y/%m/%d',cutoff)),
        'if_basis': ('Sina IF0 / 000300',futures,(cutoff,)),
        'sse': ('SSE',shanghai,()),
        'shares159915': ('SZSE',shenzhen,(day,)),
    }
    for code in ('513100','513120'):
        work['nav'+code]=('Eastmoney',nav,(code,day))
    if slot=='close':
        for key in ('usdcny','hkdcny'):
            work[key]=('Sina FX daily',fx_history,(key,day))
    with ThreadPoolExecutor(4) as pool:
        scheduled={pool.submit(fn,*args):(name,src) for name,(src,fn,args) in work.items()}
        for future in as_completed(scheduled):
            name,src=scheduled[future]
            try:
                series=future.result()
                with db:
                    if name=='sse':
                        for item in series:
                            code=item['SEC_CODE']
                            if code not in funds:
                                continue
                            d=date.fromisoformat(item['STAT_DATE']).isoformat()
                            qty=int(Decimal(item['TOT_VOL'])*10000)
                            if d<=day and qty>0:
                                save(db,'shares'+code,{d:qty},src)
                    else:
                        save(db,name,series,src)
            except Exception as exc:
                issues.append('%s 数据获取失败（%s）'%(name,type(exc).__name__))

    for code,info in funds.items():
        if code in ('513100','513120'):
            m=latest(db,'nav'+code,day)
            if m['value']:
                info.update(nav=m['value'],nav_date=m['date'],premium=info['price']/m['value']-1)
            else:
                issues.append(code+' 无已发布净值')
            if not info['iopv']:
                issues.append(code+' 缺少盘中估算参考值')
        official=latest(db,'shares'+code,day)
        if official['value']:
            info.update(shares=official['value'],shares_date=official['date'],shares_source=official['source'])
        if info['shares']:
            # Source quote timestamp is not the effective date of fund shares.
            # Keep separate series for vendor-indicated and officially dated values.
            origin=info['shares_source']
            key='shares'+code if origin in ('SSE','SZSE') else 'vendor_shares'+code
            asof=info['shares_date'] or day
            with db:
                save(db,key,{asof:info['shares']},origin)
            last=latest(db,key,(date.fromisoformat(asof)-timedelta(days=1)).isoformat())
            if last['value']:
                info.update(shares_delta=info['shares']-last['value'],shares_delta_from=last['date'])
    risk={}
    for key in ('usdcny','hkdcny','vix','qvix','if_basis'):
        ref=fx.get(key) or latest(db,key,yesterday if key=='vix' else cutoff)
        min_day=(date.fromisoformat(day)-timedelta(days=5)).isoformat() if key=='vix' else cutoff
        stale=not ref['date'] or ref['date']<min_day
        if stale:
            issues.append(key.upper()+' 过期或缺失，最近日期 '+(ref['date'] or '未知'))
            ref.update(last_value=ref['value'],value=None)
        ref['stale']=stale
        if key=='if_basis':
            ref['unit']='ratio'
            ref['contract']='IF0'
        if key=='qvix' and ref['date']!=day:
            ref.update(last_value=ref.get('last_value',ref['value']),value=None,stale=True)
            if not stale:
                issues.append('QVIX 无当日可核验值')
        risk[key]=ref
    return risk
