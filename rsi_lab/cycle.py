"""Bounded candidate generator and evaluator. No arbitrary generated code.
No right to change live signals, the promotion standard or execution policy.
"""
from dataclasses import asdict, replace
from datetime import date
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from .ops import database, encode, ROOT, store, HISTORY
from .replay import Unverified, Strategy, SPECS, e, market, cash, analysis, END
from v10_live.data import CACHE_DIR, _load_seed, _read_state

CASES = (('close',1),('close',11),('open',11))
BUDGET = 4
HORIZON = 60
ACTIVE = ('纸面观察','待复核')
THEMES = {
    'recovery':'恢复交易时核验候选本身，避免其他品种反弹引发弱势买入',
    'size':'改变长期偏离观测窗口，检验试仓对均线长度的依赖',
    'protection':'反弹后分批收缩风险，检验持仓峰值回吐',
    'rotation':'避免急跌后换入另一个跌破均线的境内品种',
}


def fingerprint():
    paths = ('v14/policy.py','research/guard_20261231/study.py','research/adaptive_20261231/model.py',
             'research/cash_20261231/study.py','rsi_lab/cycle.py','rsi_lab/replay.py',
             'research/dynamic_20261216/engine.py','v13/policy.py','v13/engine.py')
    return hashlib.sha256(b''.join((store.ROOT/p).read_bytes() for p in paths)).hexdigest()


def options():
    for slow in (500,400,600,250):
        for vol in ('sqrt','bear','entry'):
            for family in THEMES:
                if family=='size' and slow==500:
                    continue
                yield dict(family=family,slow=slow,vol=vol)


def proposal(db):
    # Allocate one slot to each mechanism; do not repeatedly refit a rejected identity.
    tried = {r[0] for r in db.execute('SELECT spec FROM trials')}
    failures = {row[0]:row[1] for row in db.execute(
            "SELECT family, COUNT(*) FROM trials WHERE status='淘汰' GROUP BY family")}
    order = sorted(THEMES,key=lambda name:failures.get(name,0))
    space = [x for x in options() if encode(x) not in tried]
    allocated=[]
    for family in order:
        arm = [x for x in space if x['family']==family]
        if arm:
            allocated.append(arm[0])
    return allocated[:BUDGET]


def factory(params,stress=False):
    if params not in list(options()):
        raise ValueError('unregistered change')
    parent=Unverified if stress else Strategy
    class Candidate(parent):
        def __init__(self,d,cfg,kind,scale=1.):
            super().__init__(d,cfg,'v14')
            f = params['family']
            self.spec=replace(self.spec,confirm=f=='recovery',handoff=f=='rotation',
                              volatility=params['vol'])
            self.rule=replace(self.rule,slow=params['slow'],protect=f=='protection')
    return Candidate


def compare(m,kind,creator,start,limit=None):
    finalized={}
    decisions={}
    for clock in ('close','open'):
        steps=e.decisions(m,clock,kind,start,limit,factory=creator)
        result=cash.execute(m,steps,clock)
        decisions[clock]=[(r['date'],r['position'],round(r['risk'],6)) for r in result]
        for c,bp in CASES:
            if c!=clock:
                continue
            metrics=analysis.metrics(cash.returns(result,bp))
            finalized[c+str(bp)]={k:metrics[k] for k in ('days','total','cagr','mdd') if k in metrics}
    return finalized,decisions


def grade(stats,base):
    failures=[]
    if stats['close1']['cagr']<.50:
        failures.append('同收年化不足50%')
    if stats['close1']['mdd']>.18:
        failures.append('同收回撤超过18%')
    for case,title in [('close11','同收高费'),('open11','次开高费')]:
        if stats[case]['cagr']<.95*base[case]['cagr']:
            failures.append(title+'年化低于基准的95%')
        if stats[case]['mdd']>base[case]['mdd']+1e-12:
            failures.append(title+'回撤扩大')
    return failures


def current_market():
    end=_read_state(CACHE_DIR/'completed.json',_load_seed())['last_completed']
    if end>=store.now_local().date().isoformat():
        raise ValueError('completed series must precede review date')
    return market(end)


def monthly(db,day):
    period=day[:7]
    if db.execute("SELECT 1 FROM reports WHERE kind='monthly' AND period=?",(period,)).fetchone():
        return
    choices=proposal(db)
    summary=[]
    if choices:
        m=current_market()
        reference,_=compare(m,'R2',Strategy,e.START,END)
        for changes in choices:
            name='实验'+store.digest(encode(changes))[:9]
            hist,_=compare(m,'v14',factory(changes),e.START,END)
            no_iopv,_=compare(m,'v14',factory(changes,True),e.START,END)
            errors=grade(hist,reference)
            # The effective execution regime must also survive the risk screen.
            if grade(no_iopv,reference):
                errors.append('无同步估值压力未通过')
            status='淘汰' if errors else '纸面观察'
            reason='、'.join(errors) or '历史门槛通过，等待独立观察'
            metrics=dict(core=hist,unverified=no_iopv,release=fingerprint(),
                         hypothesis=THEMES[changes['family']],research_cutoff=m.dates[-1])
            row=hist['close1']
            db.execute('INSERT INTO trials VALUES(?,?,?,?,?,?,?,?)',
                       (name,day,changes['family'],encode(changes),encode(metrics),status,
                        reason,row['cagr']-row['mdd']))
            db.execute('INSERT INTO review_logs VALUES(?,?,?,?)',(day,name,status,reason))
            summary.append('{} · {}。核心年化 {:.2%}，回撤 {:.2%}。{}'.format(
                name,THEMES[changes['family']],row['cagr'],row['mdd'],status))
    else:
        summary.append('已测完登记的候选空间，等待新假设，不重复挑选旧参数')
    result=[period+' 每月预算上限四项，冻结历史和无估值情景均核验，不能自动更换主策略']+summary
    db.execute('INSERT INTO reports VALUES(?,?,?,?)',('monthly',period,day,encode(result)))


def change(db,row,day,status,reason):
    db.execute('UPDATE trials SET status=?, reason=? WHERE name=?',(status,reason,row['name']))
    db.execute('INSERT OR REPLACE INTO review_logs VALUES(?,?,?,?)',(day,row['name'],status,reason))


def forward(db,day):
    active=db.execute("SELECT * FROM trials WHERE status IN (?,?)",ACTIVE).fetchall()
    if not active:
        return
    m=current_market()
    for row in active:
        if json.loads(row['metrics'])['release']!=fingerprint():
            change(db,row,day,'回退','执行实现已更改，旧证据封存')
            continue
        dates=[d for d in m.dates if d>row['born']]
        if len(dates)<2:
            continue
        # Independent post-birth replay with the same closing marks and costs.
        hist,a=compare(m,'v14',factory(json.loads(row['spec']),True),dates[0])
        ref,b=compare(m,'v14',Unverified,dates[0])
        differences=sum(x[1:]!=y[1:] for x,y in zip(a['open'],b['open']))
        new=dict(results=hist,benchmark=ref,disagreements=differences,through=dates[-1])
        db.execute('INSERT OR IGNORE INTO studies VALUES(?,?,?)',(row['name'],dates[-1],encode(new)))
        if len(dates)<HORIZON:
            continue
        # Check at fixed 60-session boundaries; no self-promotion into production.
        previous=db.execute('SELECT COUNT(*) FROM review_logs WHERE name=? AND action=?',
                            (row['name'],'待复核')).fetchone()[0]
        boundary=HORIZON*(previous+1)
        if len(dates)<boundary:
            continue
        if len(dates)>boundary:
            hist,a=compare(m,'v14',factory(json.loads(row['spec']),True),dates[0],dates[boundary-1])
            ref,b=compare(m,'v14',Unverified,dates[0],dates[boundary-1])
            differences=sum(x[1:]!=y[1:] for x,y in zip(a['open'],b['open']))
        ok=all(hist[k]['total']>=ref[k]['total'] and hist[k]['mdd']<=ref[k]['mdd'] for k in ref)
        if differences>=10 and ok:
            change(db,row,day,'待复核','独立收盘回放通过，等待人工检查真实可执行报价')
        else:
            change(db,row,day,'回退','独立回放优势或不同决策样本不足，保留原版本')


def run():
    day=store.now_local().date().isoformat()
    with store.file_lock(ROOT/'cycle.lock'),database() as db:
        forward(db,day)
        if '--monthly' in sys.argv:
            monthly(db,day)
        print(day,'research decisions',dict(db.execute('SELECT status,count(*) FROM trials GROUP BY status')))


if __name__=='__main__':
    run()
