"""Raw ETF units in CNY, one account per model, no retrospective filling."""
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from math import isfinite, isclose, prod
from pathlib import Path

import signal_store as store
from research.adaptive_20261231.model import own
from research.cash_20261231.study import breadth, A, OTHER
from research.guard_20261231.study import signal
from v10_live.policy import Snapshot
from v12.reference import Portfolio
from v12_live.constants import ASSETS, CASH
from v12_live.profile import load_profile
from v13.engine import allocate
from . import SCHEMA, NAMES, CURRENCY
from .policy import Strategy, SPECS
from .runtime import require

BAND = .10
FEE = .0001
CROSS = ('513100','513120')
MONEY = (CASH,CURRENCY)
REASONS = {'red':'市场风险否决，清仓并暂停抄底','wait':'市场尚未恢复，继续空仓',
           'triple':'目标 20 日、60 日动量和趋势评分均非正，空仓',
           'limit':'高位回落或弱市波动升高，限制风险仓位',
           'trend':'普通动量轮动或后备排名','cash':'持有货币 ETF',
           'dip_entry':'超跌信号建仓','dip_hold':'抄底保护期'}
MODEL_FIELDS = ('entry','dip_strength','heat','low','bounce','initial','sigma0','entry_limit','off','pending')


def release():
    """Never silently reassign historical forward data to a changed rule."""
    files = ['v14/policy.py','v14/ledger.py','v14/fairvalue.py','research/guard_20261231/study.py',
             'research/adaptive_20261231/model.py','v13/policy.py','research/cash_20261231/study.py']
    definitions = {k:asdict(v) for k,v in SPECS.items()}
    return store.digest(json_text(dict(schema=SCHEMA,fee=FEE,band=BAND,specs=definitions,
        code={p:sha256((store.ROOT/p).read_bytes()).hexdigest() for p in files})))


def json_text(obj):
    import json
    return json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False)


def positive(x):
    require(isinstance(x,(int,float)) and isfinite(x) and x>0, "非正价格、份额或净值")
    return x


def check_mark(x,y):
    require(isclose(x,y,rel_tol=1e-10,abs_tol=1e-12),"账本或总回报价格校验失败")


def validate_book(book):
    require(book["schema"]==SCHEMA and book["release"]==release() and book["mode"]=="forward",
            "V14 版本不符，需独立开立新版本")
    require(set(book["accounts"])==set(NAMES),"影子账户缺少模型")
    dates = None
    for name,s in book["accounts"].items():
        require(s["name"]==NAMES[name] and s["target"] in ASSETS+(CURRENCY,), "未知持仓")
        events = s["events"]
        sequence = [x['date'] for x in events]
        require(sequence and sequence==sorted(set(sequence)) and
                sequence[-1]==book["date"] and sequence[0]==s["start_date"] and
                (dates is None or dates==sequence),"影子交易日不连续")
        dates=sequence
        require(s['entry_day'] in dates and events[-1]['target']==s['target'], "入场状态异常")
        require(set(s["weights"])==set(s['units'])==set(s['marks']) and
                set(s['units'])<=set(ASSETS+(CURRENCY,)), "持有份额与仓位不匹配")
        require(s['target'] in s['units'] and set(s['units'])<={s['target'],CASH} and
                (s['target']!=CURRENCY or set(s['units'])=={CURRENCY}),"账本腿与目标不一致")
        check_mark(sum(s["weights"].values()),1.)
        for c,u in s['units'].items():
            check_mark(positive(u)*positive(s['marks'][c]),positive(s['nav'])*positive(s['weights'][c]))
        check_mark(s['nav'],events[-1]['nav'])
        check_mark(s['risk_weight'],sum(w for k,w in s['weights'].items() if k not in MONEY))
        check_mark(s['peak'],max(1.,max(positive(x['nav']) for x in events)))


def verify_action(action):
    require(isinstance(action,dict) and action.get("verification") and not action.get("not_observed"),
            "缺少有效的当日公司行动")
    split,cash = positive(action['split_ratio']),action['cash_per_old_share']
    require(isfinite(cash) and cash>=0,"分红异常")
    return split,cash


def features(data,seed,state,quotes,actions):
    """Recreate the extra risk fields using the exact provisional TR observation."""
    day=data['date']
    rows={}
    if quotes is not None:
        require(set(quotes)==set(ASSETS) and actions and set(actions)==set(ASSETS),
                "缺正式全池报价或行动")
    for c in ASSETS:
        row = dict(data['assets'][c])
        prior = seed['tr'][c]+state['assets'][c]['tr']
        row['close']=positive(row['tr_mark'])
        if quotes is not None:
            q = quotes[c]
            require(q['date']==day and datetime.fromisoformat(row['timestamp']).strftime('%Y-%m-%d %H:%M:%S')==
                    q['timestamp'],"报价时刻与指标不符")
            split,div = verify_action(actions[c])
            old = (state['assets'][c]['raw'] or seed['raw'][c])[-1]
            check_mark(row['close']/prior[-1][2],(split*positive(q['price'])+div)/positive(old[2]))
            splits = prod(x['split_ratio'] for x in state['assets'][c]['actions'].values())
            check_mark(row['implied_seed_volume'],positive(q['volume'])/(splits*split))
        tail = prior[-599:]
        x = [r[2] for r in tail]+[row['close']]
        v = [r[3] for r in tail]+[row['implied_seed_volume']]
        row.update({k:float(y[-1]) for k,y in own(x,v).items()})
        if c!=CASH:
            require(row['valid']>.5 and all(isfinite(row[k]) for k in
                    ('annual_daily','vol20','z250','shock','ma5','ma20')), "风控指标未就绪")
        rows[c] = row
    calendar = state['calendar']+[day]
    i = len(calendar)-1
    d = Snapshot(rows,i,False)
    x = breadth(d,i)
    require(x['valid'] and x['domestic']==len(A) and x['alternatives']==len(OTHER),
            "风险广度不完整")
    x['shock'] = all(2*sum(d.value(i,c,'shock')>=1 for c in group)>len(group)
                     for group in (A,OTHER))
    x['strict_veto'] = signal(SPECS['strict_sqrt'],x)[0]
    x['shock_veto'] = signal(SPECS['shock_sqrt'],x)[0]
    d.days={i:x}
    return d,calendar


def value(old,state,quotes,actions,day):
    """Account for entitlements on skipped sessions without inserting any orders."""
    if old is None:
        return 1.,{CURRENCY:1.},[],{}
    last=old['events'][-1]['date']
    require(last in state['calendar'] and last<day,"缺少上次虚拟估值日")
    for c,checked in old['settled'].items():
        actual = verify_action(state['assets'][c]['actions'].get(last))
        for a,b in zip(actual,checked):
            check_mark(a,b)
    units = dict(old['units'])
    values,settled,changes = {},{},[]
    for c,u in units.items():
        if c==CURRENCY:
            values[c]=u
            continue
        asset=state['assets'][c]
        lookup={row[0]:row[2] for row in asset['raw']}
        dates=[d for d in state['calendar'] if last<d<day]+[day]
        for d in dates:
            current = d==day
            a = actions[c] if current else asset['actions'].get(d)
            if a and a.get('not_observed'):
                require(not current and d not in lookup and a['verification']=='bracketed_no_action_interval'
                    and a['split_ratio']==1 and a['cash_per_old_share']==0 and
                    a['previous_quote_date']<d<a['next_quote_date'],"不可核验的停牌空缺")
                continue
            split,cash = verify_action(a)
            px = positive(quotes[c]['price'] if current else lookup.get(d))
            if split!=1 or cash:
                changes.append(dict(date=d,code=c,split=split,dividend=u*cash,mark=px))
            u *= split+cash/px
            if current:
                settled[c]=[split,cash]
                values[c]=u*px
    nav = positive(sum(values.values()))
    return nav,{c:v/nav for c,v in values.items()},changes,settled


def premium_check(target,d,i,quotes,hub):
    """Only independent, explicitly trusted and contemporaneous fair value can qualify."""
    row = hub.get(target) or {}
    if not quotes or not isinstance(row,dict) or row.get('iopv_trusted') is not True:
        return False,'缺少可信同步估值'
    try:
        mark = quotes[target]
        quote_at = datetime.fromisoformat(mark['timestamp']).replace(tzinfo=store.TZ)
        valuation = datetime.fromisoformat(row['iopv_at'])
        if valuation.tzinfo is None:
            valuation = valuation.replace(tzinfo=store.TZ)
        spread = positive(mark['price'])/positive(row['iopv'])-1
        if not 0<=(quote_at-valuation).total_seconds()<=60:
            return False,'估值过时或晚于信号'
        if spread>d.value(i,target,'vol20'):
            return False,'估算溢价超过一倍历史日波动'
        return True,'同步估值校验通过'
    except (KeyError,ValueError,TypeError,OverflowError):
        return False,'估值字段待核验'


def restore(old,d,cfg,name,calendar):
    model = Strategy(d,cfg,name)
    state = Portfolio()
    if old:
        prev=old['target']
        state.holding=CASH if prev==CURRENCY else prev
        state.age=len(calendar)-1-calendar.index(old['entry_day'])
        state.asset_peak=old['asset_peak']
        if old['crash_day']:
            state.lock_until=calendar.index(old['crash_day'])+cfg['crash_lock']
        for k in MODEL_FIELDS:
            setattr(model,k,old['memory'][k])
    return model,state


def decide(name,cfg,d,calendar,old,state,quotes,actions,hub):
    day,i = calendar[-1],len(calendar)-1
    preview = quotes is None
    previous = old['target'] if old else CURRENCY
    if preview:
        before = old['weights'] if old else {CURRENCY:1.}
    else:
        nav,before,changes,settled=value(old,state,quotes,actions,day)
    model,acct=restore(old,d,cfg,name,calendar)
    target,(w,),info=model.decision(i,acct)
    require(w is not None and target in ASSETS,"没有合法的目标仓位")
    intended=CURRENCY if info['reason']=='flat' else target
    target=intended
    reason=REASONS[info.get('why',info['reason'])]
    if info['crash'] and name=='v14':
        reason='超跌试仓，按 MA250 与 MA500 标准化偏离定仓'
    if info['panic'] and not info['protected']:
        reason='急跌退出，'+reason
    premium = '无需校验'
    desired=w
    if name=='v14' and target in CROSS and w>before.get(target,0.)+1e-12:
        ok,premium=premium_check(target,d,i,quotes,hub)
        if not ok:
            if previous==target:
                w=before[target]
                reason=premium+'，禁止加仓'
            else:
                target,w=CURRENCY,0.
                info=dict(info,reason='flat',why='valuation',crash=False)
                reason=premium+'，不买入跨境目标，持有现金'
    was_risk = sum(w0 for c,w0 in before.items() if c not in MONEY)
    switched=target!=previous or not old
    adjust = switched or abs(w-was_risk)>=BAND
    if adjust:
        weights={CURRENCY:1.} if target==CURRENCY else allocate(target,w)
    else:
        weights=before
    risk=sum(v for c,v in weights.items() if c not in MONEY)
    if switched:
        code=CASH if target==CURRENCY else target
        model.filled(acct,code,d.price(i,code),info,i)
    entry_day = day if switched else old['entry_day']
    remaining = max(0,acct.lock_until-i)
    action = ('空仓' if previous==CURRENCY else '清仓') if target==CURRENCY else (
        '建仓' if previous==CURRENCY else '换仓' if switched else '调整仓位' if adjust else '持有')
    result = dict(name=NAMES[name],target=target,intended=intended,desired_risk=desired,
        weights=weights,risk_weight=risk,reason=reason,action=action,premium_status=premium,
        locked=remaining>0,lock_remaining=remaining,interrupted=bool(info.get('interrupted')))
    if preview:
        return result
    turnover=sum(abs(before.get(c,0.)-weights.get(c,0.)) for c in ASSETS)
    fee=FEE*turnover if old else 0.
    nav=positive(nav*(1-fee))
    marks={c:1. if c==CURRENCY else quotes[c]['price'] for c in weights}
    peak=max(old['peak'] if old else 1.,nav)
    ret=nav/old['nav']-1 if old else 0.
    drawdown=nav/peak-1
    event=dict(date=day,target=target,nav=nav,ret=ret,turnover=turnover,fee=fee,weights=weights,
               risk_weight=risk,reason=reason,changes=changes)
    result.update(units={c:nav*w0/marks[c] for c,w0 in weights.items()},marks=marks,
        settled=settled,nav=nav,start_date=old['start_date'] if old else day,peak=peak,
        last_return=ret,drawdown=drawdown,max_drawdown=min(old['max_drawdown'] if old else 0.,drawdown),
        entry_day=entry_day,asset_peak=acct.asset_peak,crash_day=entry_day if remaining else None,
        memory={k:getattr(model,k,None) for k in MODEL_FIELDS},
        orders=(old['orders'] if old else 0)+int(turnover>0),
        events=(old['events'] if old else [])+[event])
    return result


def decide_all(data,seed,state,book,quotes,actions,valuation=None):
    cfg=load_profile()['config']
    d,calendar=features(data,seed,state,quotes,actions)
    # Only valuation inputs sealed together with this official quote may qualify.
    # A subsequent market report must never change an earlier decision.
    hub=valuation or {}
    accounts={name:decide(name,cfg,d,calendar,(book['accounts'][name] if book else None),
                          state,quotes,actions,hub) for name in NAMES}
    return dict(schema=SCHEMA,release=release(),date=data['date'],signal_id=data['signal_id'],
                market=d.days[len(calendar)-1],accounts=accounts,mode='preview' if quotes is None else 'forward',
                quote_time=min(x['timestamp'] for x in data['assets'].values()))
