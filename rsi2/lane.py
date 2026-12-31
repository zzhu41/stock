"""Read-only consumer of certified daily inputs and the RSI2 active manifest.

Write only data/rsi2. Each independent book commits a candidate and a
same-session V14 comparator together. No network, trading or push interface.
"""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import re

import signal_store as store
from rsi_lab import capture
from v12_live.constants import ASSETS, CASH
from v12_live.profile import load_profile
from v14 import ledger, runtime, CURRENCY
from v14.ledger import BAND, CROSS, FEE, MODEL_FIELDS, MONEY, allocate, check_mark, positive
from v14.runtime import require, signed
from .formula import engine_id, factory, identity
from .lab import ACTIVE, MAX_ACTIVE

ROOT = store.ROOT/'data/rsi2'
ID = re.compile(r's2_[0-9a-f]{16}')
SCHEMA = 1


def release():
    """Pin this adapter as well as the compiled expressions and V14 conventions."""
    return store.digest(ledger.json_text(dict(engine=engine_id(), parent=ledger.release(),
        schema=SCHEMA, adapter=sha256(Path(__file__).read_bytes()).hexdigest())))


def manifest(root):
    obj = runtime.read(root/'active.json')
    require(obj['schema']==SCHEMA and obj['engine']==engine_id() and
            isinstance(obj['items'],list) and len(obj['items'])<=MAX_ACTIVE, '旁路注册版本或数量不符')
    # A crash between authoritative research commit and projection refresh
    # must not revive a withdrawn formula from an old active.json.
    path = root/'state.json'
    if root.resolve()==ROOT.resolve() or path.exists():
        state = runtime.read(path)
        expected = [{k:r[k] for k in ('id','name','born','spec')}
                    for r in state['records'] if r['status'] in ACTIVE]
        require(state['engine']==obj['engine'] and expected==obj['items'], '发布清单未同步')
    return obj


def checked_item(item):
    require(ID.fullmatch(item['id']) and isinstance(item['spec'],dict) and
            identity(item['spec'])==item['id'], '策略标识与定义不符')
    require(isinstance(item['name'],str) and 0<len(item['name'])<=128,
            '无效名称')
    require(date.fromisoformat(item['born']).isoformat()==item['born'], '无效注册日')
    return {k:item[k] for k in ('id','born','spec','name')}


def inputs(journal,preview):
    day = journal['date']
    meta = journal['account_states'][store.PRIMARY_ACCOUNT]['data_metadata']
    quotes = None
    if not preview:
        # A missing mirror is recoverable from the committed quote set.
        # A conflicting mirror is never accepted, no quotes are re-fetched.
        quotes = meta.get('official_quotes')
        mirror = runtime.OFFICIAL/(day+'.json')
        if mirror.exists():
            body = runtime.read(mirror)
            require(body['date']==day and body['signal_id']==journal['signal_id']
                    and (not quotes or body['quotes']==quotes), '正式报价不符')
            quotes = body['quotes']
        require(bool(quotes),'无同批报价')
        runtime._fresh(quotes,day)
    seed,state = capture.market()
    data = capture.build(journal,day,runtime.stamp(),seed,state)
    actions = meta.get('today_actions')
    d,calendar = ledger.features(data,seed,state,quotes,actions)
    return (load_profile()['config'],d,calendar,state,quotes,actions,meta.get('verified_values',{}))


def decide(spec,old,cfg,d,calendar,state,quotes,actions,hub):
    """Apply a restricted candidate through the same cash and split conventions."""
    day,i = calendar[-1],len(calendar)-1
    parent,acct = ledger.restore(old,d,cfg,'v14',calendar)
    model = factory(spec)(d,cfg,'v14')
    if old:
        for k in MODEL_FIELDS:
            setattr(model,k,getattr(parent,k))
    previous = old['target'] if old else CURRENCY
    if quotes is not None:
        nav,before,changes,settled = ledger.value(old,state,quotes,actions,day)
    else:
        before = old['weights'] if old else {CURRENCY:1.}
    c,(weight,),info = model.decision(i,acct)
    require(c in ASSETS and isfinite(weight) and 0<=weight<=1 and
            (c==CASH)==(weight==0), '无效目标或风险权重')
    target = CURRENCY if info['reason']=='flat' else c
    intended,desired = target,weight
    why = info.get('why',info['reason'])
    reason = ('实验因子动态调整风险仓位' if why=='factor' else ledger.REASONS.get(why,'组合规则'))
    if info['panic'] and not info['protected']:
        reason = '急跌退出，'+reason
    if target in CROSS and weight>before.get(target,0.)+1e-12:
        ok,note = ledger.premium_check(target,d,i,quotes,hub)
        if not ok:
            if previous==target:
                weight = before[target]
                reason = note+'，禁止加仓'
            else:
                target,weight = CURRENCY,0.
                info = dict(info,reason='flat',why='valuation',crash=False)
                reason = note+'，持有现金'
    switched = previous!=target or not old
    adjust = switched or abs(weight-sum(v for k,v in before.items() if k not in MONEY))>=BAND
    weights = before
    if adjust:
        weights = {CURRENCY:1.} if target==CURRENCY else allocate(target,weight)
    risk = sum(w for k,w in weights.items() if k not in MONEY)
    action = ('空仓' if previous==CURRENCY else '清仓') if target==CURRENCY else (
        '建仓' if previous==CURRENCY else '换仓' if switched else '调整仓位' if adjust else '持有')
    factor = info.get('factor')
    if factor is not None:
        factor = float(factor)
        require(isfinite(factor),'因子未就绪')
    result = dict(target=target,intended=intended,desired_risk=desired,risk_weight=risk,
                  factor=factor,action=action,reason=reason,weights=weights)
    if quotes is None:
        return result
    if switched:
        code = CASH if target==CURRENCY else target
        model.filled(acct,code,d.price(i,code),info,i)
    entry = day if switched else old['entry_day']
    turnover = sum(abs(weights.get(k,0.)-before.get(k,0.)) for k in ASSETS)
    fee = turnover*FEE if old else 0.
    nav = positive(nav*(1-fee))
    peak = max(old['peak'] if old else 1.,nav)
    ret = nav/old['nav']-1 if old else 0.
    dd = nav/peak-1
    marks = {k:1. if k==CURRENCY else quotes[k]['price'] for k in weights}
    event = dict(date=day,target=target,risk_weight=risk,ret=ret,nav=nav,weights=weights,
                 reason=reason,factor=factor,changes=changes,turnover=turnover,fee=fee)
    result.update(entry_day=entry,crash_day=entry if acct.lock_until>i else None,
        start_date=old['start_date'] if old else day,asset_peak=acct.asset_peak,
        nav=nav,peak=peak,drawdown=dd,max_drawdown=min(dd,old['max_drawdown'] if old else 0.),
        events=(old['events'] if old else [])+[event],settled=settled,marks=marks,
        units={k:nav*w/positive(marks[k]) for k,w in weights.items()},
        memory={k:getattr(model,k,None) for k in MODEL_FIELDS})
    return result


def validate(book,item,version):
    require(book['schema']==SCHEMA and book['release']==version and
            book['item']==item and book['mode']=='forward','版本或账户不符')
    common = None
    for key in ('candidate','baseline'):
        a = book[key]
        dates = [x['date'] for x in a['events']]
        require(dates and dates==sorted(set(dates)) and dates[0]>item['born'] and
                dates[0]==a['start_date'] and dates[-1]==book['date'] and
                a['entry_day'] in dates and (common is None or common==dates),
                '账户时间不连续')
        common = dates
        require(set(a['marks'])==set(a['units'])==set(a['weights']) and
                a['target'] in a['weights'] and a['target']==a['events'][-1]['target'] and
                set(a['units'])<=set(ASSETS+(CURRENCY,)) and
                set(a['units'])<={CASH,a['target']} and
                (a['target']!=CURRENCY or set(a['units'])=={CURRENCY}), '账户资产不符')
        check_mark(sum(a['weights'].values()),1.)
        for c,u in a['units'].items():
            check_mark(positive(u)*positive(a['marks'][c]),positive(a['nav'])*positive(a['weights'][c]))
        check_mark(a['risk_weight'],sum(w for c,w in a['weights'].items() if c not in MONEY))
        prev,peak,mdd = 1.,1.,0.
        for j,ev in enumerate(a['events']):
            check_mark(positive(ev['nav'])/prev-1,ev['ret'])
            check_mark(ev['fee'],FEE*ev['turnover'] if j else 0.)
            prev = ev['nav']
            peak = max(peak,prev)
            mdd = min(mdd,prev/peak-1)
        check_mark(a['events'][0]['nav'],1.)
        check_mark(prev,a['nav'])
        check_mark(peak,a['peak'])
        check_mark(a['max_drawdown'],mdd)
        check_mark(a['drawdown'],prev/peak-1)


def project(book):
    item,a,b = book['item'],book['candidate'],book['baseline']
    out = dict(id=item['id'],name=item['name'],mode=book['mode'],date=book['date'],
        born=item['born'],target=a['target'],intended=a['intended'],action=a['action'],
        risk=a['risk_weight'],reason=a['reason'],factor=a['factor'],baseline_target=b['target'],
        baseline_risk=b['risk_weight'],baseline_nav=b.get('nav'),baseline_drawdown=b.get('drawdown'),
        baseline_max_drawdown=b.get('max_drawdown'),
        start_date=a.get('start_date'),nav=a.get('nav'),drawdown=a.get('drawdown'),
        max_drawdown=a.get('max_drawdown'),events=[])
    if book['mode']=='forward':
        out['events']=[dict(day=x['date'],ret=x['ret'],nav=x['nav'],target=x['target'],
                            risk=x['risk_weight'],baseline_nav=y['nav'],baseline_ret=y['ret'],
                            baseline_target=y['target'],baseline_risk=y['risk_weight'],
                            turnover=x['turnover'],baseline_turnover=y['turnover'])
                       for x,y in zip(a['events'],b['events'])]
    return out


def _publish(root,mode,day,accounts,errors,config):
    path = root/'lane.json'
    data = dict(schema=SCHEMA,mode=mode,date=day,accounts=accounts,errors=errors,
                status=('partial' if accounts else 'failed') if errors else 'ok',
                manifest=config['checksum'],engine=config['engine'],order_submission=False)
    try:
        prior = store.read_json(path,{})
    except (ValueError, OSError):
        prior = None  # This is a reconstructible projection; private books remain authoritative.
    if (isinstance(prior,dict) and prior.get('checksum')==store.record_digest(prior)
            and all(data[k]==prior.get(k) for k in data)):
        return prior
    result = signed(dict(data,published_at=runtime.stamp().isoformat()))
    def same():
        require(manifest(root)['checksum']==config['checksum'],'发布清单已变更')
    store.atomic_json(path,result,validator=same)
    return result


def run(preview=False,root=None):
    root = Path(root or ROOT)
    root.mkdir(exist_ok=True,parents=True,mode=0o700)
    with store.file_lock(root/'lane.lock'):
        config = manifest(root)
        day = runtime.stamp().date().isoformat()
        counts = Counter(row.get('id') for row in config['items']
                         if isinstance(row,dict) and isinstance(row.get('id'),str))
        accounts,errors = {},{}
        version = release()
        journal = store.load_journal()
        signal_day = (journal or {}).get('date')
        source = None
        def unchanged():
            require(manifest(root)['checksum']==config['checksum'],'发布清单已变更')
            require((store.load_journal() or {}).get('checksum')==journal['checksum'],'正式信号变更')
            runtime._fresh(source[4],day)
        for row in config['items']:
            key = row.get('id') if isinstance(row,dict) else None
            if not isinstance(key,str) or not ID.fullmatch(key):
                errors['global']='无效候选编号'
                continue
            try:
                require(counts[key]==1,'清单重复')
                item = checked_item(row)
                path = root/'books'/(key+'.json')
                marker = root/'started'/key
                old = None
                if path.exists():
                    old = runtime.read(path)
                    validate(old,item,version)
                    require(old['date']<=day,'账本日期晚于当前时间')
                    accounts[key] = project(old)
                    if preview or old['date']==day:
                        if not preview and signal_day==day:
                            require(old['signal_id']==journal['signal_id'],'正式信号同日冲突')
                        if not marker.exists() and not preview:
                            store.atomic_text(marker,old['candidate']['start_date'])
                        continue
                require(old or not marker.exists(),'账本缺失，不允许自动重置')
                if not preview and item['born']>=day:
                    continue
                require(signal_day and signal_day<=day and (preview or signal_day==day)
                        and store.primary_target(journal) in ASSETS,'正式信号未就绪')
                if source is None:
                    source = inputs(journal,preview)
                cfg,d,cal,st,q,acts,fv = source
                candidate = decide(item['spec'],old['candidate'] if old else None,*source)
                baseline = ledger.decide('v14',cfg,d,cal,old['baseline'] if old else None,st,q,acts,fv)
                book = dict(schema=SCHEMA,release=version,mode='preview' if preview else 'forward',
                            date=signal_day,item=item,signal_id=journal['signal_id'],
                            candidate=candidate,baseline=baseline)
                if not preview:
                    validate(book,item,version)
                    book = signed(book)
                    store.atomic_json(path,book,validator=unchanged)
                    if not marker.exists():
                        store.atomic_text(marker,day)
                accounts[key]=project(book)
            except Exception as exc:
                # Only steady codes and curated diagnostics are safe on a public board.
                errors[key]=str(exc) if isinstance(exc,runtime.CheckError) else '该策略核验失败，保留原账本'
        active = any(a['mode']=='forward' for a in accounts.values())
        mode = 'forward' if active or not preview else 'preview'
        return _publish(root,mode,signal_day if preview and not active and signal_day else day,
                        accounts,errors,config)


def main():
    import sys
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--preview',action='store_true')
    args=ap.parse_args()
    if not args.preview and store.trading_day(store.now_local().date().isoformat()) is False:
        return 0
    try:
        result=run(args.preview)
        print(result['date'],result['mode'],result['status'],'accounts',len(result['accounts']))
        return int(bool(result['errors']))
    except Exception as exc:
        print('RSI2 旁路未推进',type(exc).__name__,file=sys.stderr)
        return 1


if __name__=='__main__':
    os.umask(0o077)
    raise SystemExit(main())
