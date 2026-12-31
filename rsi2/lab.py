"""Monthly proposal freeze, isolated historical trial, signed shadow publication."""
import argparse
from datetime import date, datetime
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from collections import Counter

import signal_store as store
from . import OUT, ROOT
from .evaluate import grade,BUDGET
from .formula import identity,engine_id,canonical,dump,program
from .genetics import propose,learn

MAX_ACTIVE=4
ADMIT=2
ACTIVE=('旁路观察','待复核')


def seal(obj):
    return dict(obj,checksum=store.record_digest(obj))


def read(path):
    x=store.read_json(path)
    if not isinstance(x,dict) or x.get('checksum')!=store.record_digest(x):
        raise ValueError('damaged research record: '+path.name)
    return x


def once(path,obj):
    if path.exists():
        if read(path)!=obj:
            raise ValueError('cannot rewrite '+path.name)
    else:
        store.atomic_json(path,obj)


def researcher_id():
    return sha256(b''.join((ROOT/'rsi2'/p).read_bytes() for p in
                  ('lab.py','genetics.py','evaluate.py','PROTOCOL.md'))).hexdigest()


def load(root):
    p=root/'state.json'
    if not p.exists():
        if any((root/x).exists() for x in ('active.json','research.json','books')):
            raise ValueError('missing research checkpoint')
        return dict(engine=engine_id(),generation=0,records=[],rounds=[],actions=[])
    state=read(p)
    if state['engine']!=engine_id():
        raise ValueError('incompatible frozen engine')
    if len({r['id'] for r in state['records']})!=len(state['records']):
        raise ValueError('duplicate strategy')
    return state


def prepare(state,day,root):
    period=day[:7]
    directory=root/'rounds'/period
    path=directory/'plan.json'
    if path.exists():
        plan=read(path)
        if (plan['generation']!=state['generation']+1 or plan['engine']!=engine_id()
                or plan['evaluator']!=researcher_id() or plan['round']!=period):
            raise ValueError('incompatible plan')
        return plan
    papers=read(root/'papers.json')
    if date.fromisoformat(papers['as_of'])>date.fromisoformat(day):
        raise ValueError('future literature')
    generation=state['generation']+1
    seed='rsi2-gp-'+period+'-'+str(generation)
    candidates,w,ops=propose(state['records'],papers['themes'],seed,day,generation)
    plan=seal(dict(schema=1,round=period,seed=seed,generation=generation,planned_at=day,
        engine=engine_id(),evaluator=researcher_id(),literature=papers['checksum'],
        weights=w,operations=ops,candidates=candidates))
    once(directory/('papers-'+papers['checksum']+'.json'),papers)
    for c in candidates:
        once(directory/'programs'/(c['id']+'.json'),seal(dict(
            spec=c['spec'],bytecode=program(c['spec']['expr']),id=c['id'],engine=engine_id())))
    once(path,plan)
    return plan


def worker(plan,root):
    path=root/'rounds'/plan['round']/'evaluation.json'
    if path.exists():
        value=read(path)
        if value['plan']!=plan['checksum']:
            raise ValueError('changed proposal')
        return value
    specs=[canonical(r['spec']) for r in plan['candidates']]
    import numpy
    proc=subprocess.run([sys.executable,'-B','-m','rsi2.evaluate'],input=dump(specs),
            universal_newlines=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=840,
            cwd=str(ROOT),env=dict(PATH='/usr/bin:/bin',PYTHONPATH=str(Path(numpy.__file__).resolve().parents[1]),OPENBLAS_NUM_THREADS='1',
                                  OMP_NUM_THREADS='1',LANG='C.UTF-8',PYTHONNOUSERSITE='1'))
    if proc.returncode:
        raise RuntimeError('worker stopped: '+str(proc.returncode)+' '+proc.stderr[-360:])
    value=json.loads(proc.stdout)
    if (value['engine']!=plan['engine'] or
            set(value['results'])!={identity(t) for t in specs}):
        raise ValueError('candidate results mismatched')
    value=seal(dict(value,plan=plan['checksum']))
    once(path,value)
    return value


def qualify(state,plan,evaluation,day):
    if evaluation['plan']!=plan['checksum'] or evaluation['through']>=day:
        raise ValueError('invalid research cutoff')
    baseline=evaluation['baseline']
    pool=[]
    occupied=[r for r in state['records'] if r['status'] in ACTIVE]
    used={r['trace'] for r in state['records']}
    for entry in plan['candidates']:
        if identity(entry['spec'])!=entry['id']:
            raise ValueError('broken identity')
        x=evaluation['results'][entry['id']]
        score,errors=grade(x,baseline)
        if x['trace'] in used:
            errors.append('与已测策略路径重复')
        used.add(x['trace'])
        pool.append(dict(entry,score=score,trace=x['trace'],metrics=x['metrics'],
                     changes=x['changes'],born=day,status='淘汰' if errors else '储备',
                     reason='，'.join(errors) or '通过观察筛选，保留独立实验名额'))
    # Never fill slots solely for a demonstration. Keep at most one per family.
    slots=min(ADMIT,MAX_ACTIVE-len(occupied))
    branches={r['family'] for r in occupied}
    for x in sorted(pool,key=lambda z:(-z['score'],z['id'])):
        if x['status']!='储备' or slots<=0 or x['family'] in branches:
            continue
        x.update(status='旁路观察',reason='通过旁路筛选；从注册后的首个有效窗口起独立计分')
        slots-=1
        branches.add(x['family'])
    state['records'].extend(pool)
    state['generation']=plan['generation']
    state['baseline']=baseline['metrics']
    state['through']=evaluation['through']
    state['rounds'].append(dict(month=plan['round'],day=day,plan=plan['checksum'],
                                evaluation=evaluation['checksum'],weights=plan['weights'],
                                operations=plan['operations']))
    return pool


def project(state,day,root):
    rows=state['records']
    items=[{k:r[k] for k in ('id','name','born','spec')} for r in rows if r['status'] in ACTIVE]
    if len(items)>MAX_ACTIVE or len({i['id'] for i in items})!=len(items):
        raise ValueError('invalid capacity')
    for row in items:
        if identity(row['spec'])!=row['id']:
            raise ValueError('candidate identity')
    names=[x['id'] for x in items]
    active=seal(dict(schema=1,engine=state['engine'],items=items))
    weights,ops=learn(rows)
    latest=state['rounds'][-1]
    notes=['每轮五个主题保留探索名额，另三个名额用于新结构、变异或交叉。',
           '本轮冻结计划后再测收益，下一轮只读已结算证据。',
           '下一轮操作权重：'+'、'.join(f'{k} {v:.1%}' for k,v in ops.items()),
           '前向评价在 60 个有效观察后进行，生产审批与旁路独立。']
    public=seal(dict(schema=1,as_of=day,round=latest['month'],generation=state['generation'],
                through=state['through'],active=names,baseline=state['baseline'],
                researcher=dict(name='受限遗传编程 · 分层探索',budget=BUDGET,
                                family_weights=weights,notes=notes),
                candidates=sorted(rows,key=lambda r:(r['id'] in names,r['born'],r['score']),reverse=True)[:160],
                notice=['旁路仅用于独立虚拟观察，历史试验不计入前向净值。',
                        '基准为 V14。核心回测不含估值限制，估值受限场景禁止新增跨境仓位。']))
    # Authoritative checkpoint first. Repair only derived projections after a crash.
    with store.file_lock(root/'lane.lock'):
        store.atomic_json(root/'state.json',seal(state))
        store.atomic_json(root/'active.json',active)
        store.atomic_json(root/'research.json',public)
    return names


def cycle(root=OUT):
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    day=store.now_local().date().isoformat()
    with store.file_lock(root/'lab.lock'):
        state=load(root)
        if state['rounds'] and state['rounds'][-1]['month']>day[:7]:
            raise ValueError('clock moved backwards')
        if not state['rounds'] or state['rounds'][-1]['month']!=day[:7]:
            plan=prepare(state,day,root)
            result=worker(plan,root)
            if store.now_local().date().isoformat()!=day:
                raise ValueError('crossed session')
            pool=qualify(state,plan,result,day)
            print('evaluation',dict(Counter(x['status'] for x in pool)))
        names=project(state,day,root)
        print('generation',state['generation'],'shadow',names)
        return names


if __name__=='__main__':
    os.umask(0o077)
    cycle()
