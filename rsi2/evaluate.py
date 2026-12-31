"""Offline evaluator. No execution of external code or data-defined callbacks."""
from dataclasses import replace
from math import isfinite
import hashlib
import json
import os
import resource
import sys

import numpy as np
from research.guard_20261231.study import END, e, cash, analysis, market
from v14.policy import Strategy
from rsi_lab.replay import Unverified
from .formula import canonical, identity, factory, engine_id

BUDGET=8
CASES=('close1','close11','open11','lag11','cash11')


def settle(m,steps,clock):
    # The common engine checks instrument changes. A weight-only resize
    # can also encounter a missing execution quote after a valid signal.
    # Keep original units, no commission, flag the untradable observation.
    trade=m.marks(clock)[0]
    fixed=[]
    missing=[]
    for j,s in enumerate(steps):
        if (s.previous==s.target and s.target not in (None,e.CASH) and
                s.weights[0] is not None and not isfinite(trade.price(s.i,s.target))):
            s=replace(s,weights=(None,))
            missing.append(j)
        fixed.append(s)
    rows=cash.execute(m,fixed,clock)
    for j in missing:
        rows[j]['untradable']=True
    return rows


def run_path(m,ctor,clock,start=e.START,end=None):
    steps=e.decisions(m,clock,'v14',start,end,factory=ctor)
    rows=settle(m,steps,clock)
    if any(x['risk'] < -1e-10 or x['risk'] > 1+1e-10 or x['turnover']>2.000001 for x in rows):
        raise ValueError('invalid exposure')
    return rows


def stats(rows,bp,sl=slice(None)):
    r=cash.returns(rows,bp)[sl]
    if not len(r) or not np.isfinite(r).all() or r.min()<=-1:
        raise ValueError('invalid path')
    stats=analysis.metrics(r)
    return dict(stats,trades=sum(x['turnover']>1.e-9 for x in rows[sl]),
                blocked=sum(x['blocked'] for x in rows[sl]))


def fingerprint(rows):
    return [(x['position'],round(x['risk'],5)) for x in rows]


def evaluate(m,spec=None,reference=None):
    core,missing=(Strategy,Unverified) if spec is None else (factory(spec),factory(spec,blocked=True))
    metrics={}
    for clock in e.CLOCKS:
        rows=run_path(m,core,clock,end=END)
        if clock=='close':
            metrics['close1']=stats(rows,1)
        metrics[clock+'11']=stats(rows,11)
    rows=run_path(m,missing,'open',end=END)
    dates=[x['date'] for x in rows]
    metrics['cash11']=stats(rows,11)
    metrics['dev']=stats(rows,11,analysis.span(dates,2014,2023))
    metrics['validation']=stats(rows,11,analysis.span(dates,2024,2025))
    metrics['recent']=stats(run_path(m,missing,'open',cash.START),11)
    marks=fingerprint(rows)
    if reference is not None and len(marks)!=len(reference):
        raise ValueError('calendar mismatch')
    return dict(metrics=metrics,changes=sum(x!=y for x,y in zip(marks,reference or [])),
                trace=hashlib.sha256(json.dumps(marks).encode()).hexdigest()), marks


def grade(result,baseline):
    a,b=result['metrics'],baseline['metrics']
    rejected=[]
    if result['changes']<10 or result['trace']==baseline['trace']:
        rejected.append('与基准有效分歧不足 10 天')
    for k,label in [('open11','核心次开'),('cash11','估值受限次开')]:
        if a[k]['cagr']<=0 or a[k]['cagr']<.9*b[k]['cagr']:
            rejected.append(label+'收益不足')
    if any(a[k]['mdd']>b[k]['mdd']+.02+1e-12 for k in CASES):
        rejected.append('压力回撤扩大超过 2 个点')
    for k,label in [('dev','开发期'),('validation','复核期')]:
        if a[k]['cagr']<.85*b[k]['cagr'] or a[k]['mdd']>b[k]['mdd']+.03+1e-12:
            rejected.append(label+'估值受限表现不足')
    if not any(a[k]['cagr']>b[k]['cagr']+1e-8 or a[k]['mdd']<b[k]['mdd']-1e-8 for k in CASES):
        rejected.append('各情景均无改善')
    # Ranking is development-only. Never sort by validation or publication dates.
    dev,ref=a['dev'],b['dev']
    score=dev['cagr']-ref['cagr']+ref['mdd']-dev['mdd']
    return score,rejected


def batch(items):
    if not isinstance(items,list) or not 0<len(items)<=BUDGET:
        raise ValueError('invalid experiment budget')
    items=[canonical(s) for s in items]
    if len(set(map(identity,items)))!=len(items):
        raise ValueError('duplicate')
    m=market()
    base,marks=evaluate(m)
    results={}
    for spec in items:
        key=identity(spec)
        value,_=evaluate(m,spec,marks)
        results[key]=value
    return dict(engine=engine_id(),through=m.dates[-1],baseline=base,results=results)


def isolate():
    # Fixed interpreter and input grammar are the boundary, not a general Python sandbox.
    resource.setrlimit(resource.RLIMIT_CPU,(600,610))
    resource.setrlimit(resource.RLIMIT_AS,(1600*1024**2,1600*1024**2))
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    def guard(event,args):
        if event.startswith(('socket.','subprocess.','os.exec','os.spawn')) or event in (
            'os.system','os.remove','os.rename','os.rmdir','os.symlink','os.link','os.truncate'):
            raise PermissionError('read-only research worker')
        if event=='open' and (args[2] or 0)&(os.O_WRONLY|os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_TRUNC):
            raise PermissionError('read-only research worker')
    sys.addaudithook(guard)


if __name__=='__main__':
    isolate()
    text=sys.stdin.buffer.read(32769)
    if len(text)>32768:
        raise ValueError('input size')
    print(json.dumps(batch(json.loads(text)),allow_nan=False))
