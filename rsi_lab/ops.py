"""Local evidence warehouse and operational reports. No webhooks, orders or external writes."""
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys

import signal_store as store
from . import capture, quotes, observe
from .observe import ROOT

HUB = store.ROOT/'data/market_hub'
HISTORY = store.ROOT/'research/guard_20261231'
VERSION = observe.VERSION


def encode(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))


def read(path):
    return store.read_json(path,{}) or {}


@contextmanager
def database(root=ROOT):
    root.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(str(root/'research.sqlite'),timeout=25)
    db.row_factory=sqlite3.Row
    try:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS records(kind TEXT,day TEXT,body TEXT,PRIMARY KEY(kind,day));
        CREATE TABLE IF NOT EXISTS prices(day TEXT,slot TEXT,code TEXT,stamp TEXT,
            price REAL,open REAL,volume REAL,PRIMARY KEY(day,slot,code));
        CREATE TABLE IF NOT EXISTS indicators(day TEXT,code TEXT,body TEXT,PRIMARY KEY(day,code));
        CREATE TABLE IF NOT EXISTS trials(name TEXT PRIMARY KEY,born TEXT,family TEXT,
            spec TEXT,metrics TEXT,status TEXT,reason TEXT,score REAL);
        CREATE TABLE IF NOT EXISTS studies(name TEXT,day TEXT,details TEXT,PRIMARY KEY(name,day));
        CREATE TABLE IF NOT EXISTS review_logs(day TEXT,name TEXT,action TEXT,reason TEXT,
            PRIMARY KEY(day,name,action));
        CREATE TABLE IF NOT EXISTS reports(kind TEXT,period TEXT,as_of TEXT,body TEXT,
            PRIMARY KEY(kind,period));
        CREATE TABLE IF NOT EXISTS history(name TEXT PRIMARY KEY,body TEXT);
        CREATE TABLE IF NOT EXISTS alerts(day TEXT,issue TEXT,first_seen TEXT,cleared TEXT,
            PRIMARY KEY(day,issue));
        ''')
        if (HUB/'market.sqlite').is_file():
            db.execute('ATTACH DATABASE ? AS market',(str(HUB/'market.sqlite'),))
        with db:
            yield db
    finally:
        db.close()


def archive(db,kind,day,data):
    value=encode(data)
    old=db.execute('SELECT body FROM records WHERE kind=? AND day=?',(kind,day)).fetchone()
    if old and old[0]!=value:
        raise ValueError('sealed input changed: '+kind+' '+day)
    db.execute('INSERT OR IGNORE INTO records VALUES(?,?,?)',(kind,day,value))


def ingest(db,day):
    path=capture.OUT/(day+'.json')
    if path.exists():
        card=capture.verify(path,day)
        archive(db,'decision',day,card)
        db.executemany('INSERT OR IGNORE INTO indicators VALUES(?,?,?)',
                    [(day,c,encode(row)) for c,row in card['assets'].items()])
    for slot in quotes.SLOTS+(quotes.LATE,):
        path=quotes.OUT/day/(slot.replace(':','')+'.json')
        if not path.exists():
            continue
        row=read(path)
        t=datetime.fromisoformat(row['received_at'])
        if row['date']!=day or row['slot']!=slot or t.date().isoformat()!=day:
            raise ValueError('invalid quote identity')
        quotes.window(t,slot)
        fields=quotes.validated(row['quotes'],t,slot)
        archive(db,'quotes_'+slot,day,row)
        db.executemany('INSERT OR IGNORE INTO prices VALUES(?,?,?,?,?,?,?)',
          [(day,slot,c,q['timestamp'],q['price'],q['open'],q['volume']) for c,q in fields.items()])
    for kind in ('cards','outcomes'):
        obj=read(ROOT/VERSION/kind/(day+'.json'))
        if obj:
            if obj.get('checksum')!=store.record_digest(obj) or obj.get('day')!=day:
                raise ValueError('invalid '+kind)
            archive(db,kind,day,obj)


def collect(db,day,rebuild=False):
    with (HISTORY/'registry.csv').open() as fp:
        db.executemany('INSERT OR IGNORE INTO history VALUES (?,?)',
                       [(r['name'],encode(r)) for r in csv.DictReader(fp)])
    # Never guess missed intraday data. Reindex only existing verified archives.
    days={day}
    if rebuild:
        days.update(p.stem for p in capture.OUT.glob('????-??-??.json'))
        days.update(p.name for p in quotes.OUT.glob('????-??-??') if p.is_dir())
    else:
        days.update((date.fromisoformat(day)-timedelta(days=i)).isoformat() for i in range(1,8))
    for when in sorted(days):
        if when<=day:
            ingest(db,when)
    from v14.runtime import public_view
    view=public_view() or {}
    if view.get('mode')=='forward':
        for k,account in view['accounts'].items():
            for event in account.get('events',[]):
                archive(db,'paper_'+k,event['date'],event)
    return view


def diagnostics(today,view,coverage):
    issues=[]
    hub=read(HUB/'latest.json')
    session=store.trading_day(today)
    if session is None:
        issues.append('交易日历未覆盖今日')
    if session:
        if not (capture.OUT/(today+'.json')).is_file():
            issues.append('当日正式决策快照缺失')
        if hub.get('as_of')!=today:
            issues.append('市场采集尚无今日记录')
        start='2027-01-04'
        if today>=start:
            if view.get('date')!=today or view.get('mode')!='forward':
                issues.append('五个账户尚未完成当日虚拟记账')
            for slot in quotes.SLOTS:
                if not (quotes.OUT/today/(slot.replace(':','')+'.json')).exists():
                    issues.append(slot+' 报价缺失，禁止补写')
        else:
            issues.append('盘中采集自 1 月 4 日起核验，今天仅预览')
        receipt=read(store.SIGNALS/'delivery.json')
        if receipt.get('date')!=today or receipt.get('status')!='sent':
            codes=sorted({a.get('errcode') for a in receipt.get('attempts',[]) if
                          type(a.get('errcode')) is int and a['errcode']})
            issues.append('原推送送达未确认'+('，接口拒绝码 '+str(codes[-1]) if codes else ''))
    if coverage.get('wide_cards',0)<coverage.get('cards',0):
        issues.append('部分交易日全市场广度不足或到达太晚，未参与对照评分')
    if coverage.get('issues'):
        issues.append('前向缺失或未评分记录涉及 %s 日'%len(coverage['issues']))
    if hub.get('status')!='ok':
        issues.append('部分市场数据缺失或过期，详见市场页')
    for path in sorted((ROOT/'jobs').glob('*.json')):
        job=read(path)
        if job.get('status')=='failed':
            issues.append('任务失败：'+path.stem+'，最近运行 '+job.get('day',''))
        if job.get('status')=='running' and (store.now_local()-datetime.fromisoformat(job['started_at'])).total_seconds()>job.get('budget',120)+45:
            issues.append('任务未完成：'+path.stem)
    if not (ROOT/'backtest.json').exists():
        issues.append('回测缓存未生成')
    return issues


def weekly(db,day):
    start = (date.fromisoformat(day)-timedelta(days=6)).isoformat()
    points=[json.loads(row[0]) for row in db.execute(
        "SELECT body FROM records WHERE kind='outcomes' AND day BETWEEN ? AND ? ORDER BY day",(start,day))]
    lines=[f'{start} 至 {day}，可评分区间 {len(points)} 个']
    for key,title in [('market','广泛弱势'),('target','普通目标三弱'),('either','两种条件并用'),('wide','全 A 股双均线广度走弱')]:
        vals=[x['paired_cash_minus_target'][key] for x in points if x['disagreement'].get(key)]
        if not vals:
            lines.append(title+'暂无可评分分歧')
        else:
            lines.append(f'{title}分歧 {len(vals)} 次，避损 {sum(v>0 for v in vals)} 次，错失上涨 {sum(v<0 for v in vals)} 次，现金相对持仓平均毛差 {sum(vals)/len(vals):+.2%}')
    for acct in ('v14','R2','base_sqrt','shock_sqrt','strict_sqrt'):
        events=[json.loads(row[0]) for row in db.execute(
            "SELECT body FROM records WHERE kind=? AND day BETWEEN ? AND ? ORDER BY day",
            ('paper_'+acct,start,day))]
        if events:
            nav=peak=1.
            dd=0.
            for x in events:
                nav*=1+x['ret']
                peak=max(nav,peak)
                dd=min(dd,nav/peak-1)
            worst=min(events,key=lambda x:x['ret'])
            lines.append(f"{acct} 虚拟收益 {nav-1:+.2%}，区间回撤 {dd:.2%}，最低单日 {worst['date']} {worst['ret']:+.2%}")
    if len(lines)==5:
        lines.append('独立前向账本待首个有效交易日，未计历史回放')
    db.execute('INSERT OR REPLACE INTO reports VALUES(?,?,?,?)',('weekly',day,day,encode(lines)))
    return lines


def public(db,day,view):
    cov=read(ROOT/VERSION/'coverage.json')
    issues=diagnostics(day,view,cov)
    now=store.now_local().isoformat()
    for issue in issues:
        db.execute('INSERT OR IGNORE INTO alerts VALUES(?,?,?,NULL)',(day,issue,now))
    for row in db.execute('SELECT issue FROM alerts WHERE day=? AND cleared IS NULL',(day,)).fetchall():
        if row['issue'] not in issues:
            db.execute('UPDATE alerts SET cleared=? WHERE day=? AND issue=?',(now,day,row['issue']))
    recent={}
    for kind in ('weekly','monthly'):
        row=db.execute('SELECT as_of,body FROM reports WHERE kind=? ORDER BY period DESC LIMIT 1',(kind,)).fetchone()
        recent[kind]=json.loads(row[1]) if row else []
    count=db.execute('SELECT count(*) FROM trials').fetchone()[0]+db.execute('SELECT count(*) FROM history').fetchone()[0]
    trials=[dict(row) for row in db.execute('SELECT name,status,reason FROM trials ORDER BY born DESC, name LIMIT 32')]
    report=dict(as_of=day,health=dict(status='partial' if issues else 'ok',issues=issues,
            coverage=cov.get('coverage',{}),scored=cov.get('scored',0),cards=cov.get('cards',0)),
            research=dict(as_of=day,registered=count,auto_promote=False,challengers=trials,**recent))
    store.atomic_json(ROOT/'public.json',report)
    return report


def recover(day):
    # Repair derived results only, never collect a retrospective tick or invent
    # a forecast. All legs must already be timestamped in immutable storage.
    from .observe import label, previous, publish
    repaired=[]
    for delta in reversed(range(7)):
        end=(date.fromisoformat(day)-timedelta(days=delta)).isoformat()
        if end<='2027-01-04' or store.trading_day(end) is not True:
            continue
        path=ROOT/VERSION/'outcomes'/(end+'.json')
        prev=previous(end)
        if path.exists() or not prev or prev<'2027-01-04':
            continue
        card=read(ROOT/VERSION/'cards'/(prev+'.json'))
        if not card:
            continue
        snapshot=capture.verify(capture.OUT/(prev+'.json'),prev)
        if card.get('snapshot')!=snapshot['checksum']:
            raise ValueError('prediction snapshot conflict')
        try:
            outcome=label(prev,end,card)
        except (ValueError,KeyError,TypeError):
            continue
        publish(path,outcome)
        repaired.append(end)
    return repaired


def main():
    from .evidence import refresh
    day=store.now_local().date().isoformat()
    with store.file_lock(ROOT/'ops.lock'):
        try:
            if '--rebuild' in sys.argv:
                print('verified derived records restored',recover(day))
            refresh(day)
            with database() as db:
                view=collect(db,day,'--rebuild' in sys.argv)
                if '--weekly' in sys.argv or not db.execute("SELECT 1 FROM reports WHERE kind='weekly'").fetchone():
                    weekly(db,day)
                result=public(db,day,view)
                print(now_string(),result['health']['status'],result['health']['issues'])
        except Exception as exc:
            # Keep the last research summary but never leave a green health
            # badge when the warehouse or a checksum fails.
            try:
                output=read(ROOT/'public.json')
            except (OSError,ValueError):
                output={}
            output['as_of']=day
            output['health']=dict(status='failed',issues=['采集或账本校验失败，停止更新。保留上次研究报告。'])
            store.atomic_json(ROOT/'public.json',output)
            print(now_string(),'audit failed',type(exc).__name__)
            raise SystemExit(1)


def now_string():
    return store.now_local().isoformat()


if __name__=='__main__':
    main()
