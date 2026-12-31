"""Evaluate only evidence from the independent post-registration paper books."""
import argparse
from datetime import date
from math import isfinite,tanh
import os
from .lab import OUT,ACTIVE,read,load,project,store
from . import lane

HORIZON=60
MIN_DIVERGENCES=10


def outcome(a,b):
    """One fixed, nonoverlapping block including the first decision interval."""
    if len(a)!=HORIZON or [x['date'] for x in a]!=[x['date'] for x in b]:
        raise ValueError('unpaired observation')
    def stats(rows):
        nav=peak=1.
        dd=0.
        for x in rows:
            nav*=1+x['ret']
            if not isfinite(nav) or nav<=0:
                raise ValueError('invalid path')
            peak=max(peak,nav)
            dd=max(dd,1-nav/peak)
        return nav-1,dd
    gain,dd=stats(a)
    ref,refdd=stats(b)
    # The last target does not yet have a subsequent realized interval.
    different=sum(x['target']!=y['target'] or abs(x['risk_weight']-y['risk_weight'])>1e-6
                   for x,y in zip(a[:-1],b[:-1]))
    passed=different>=MIN_DIVERGENCES and gain>=ref and dd<=refdd
    # A lack of different actions is not an investment failure.
    reward=tanh(10*(gain-ref+refdd-dd)) if different>=MIN_DIVERGENCES else None
    return dict(start=a[0]['date'],end=a[-1]['date'],gain=gain,dd=dd,reference=ref,
                reference_dd=refdd,differences=different,passed=passed,reward=reward)


def review_one(row,book,day):
    entry={k:row[k] for k in ('id','name','spec','born')}
    lane.validate(book,entry,lane.release())
    if book['date']>day:
        raise ValueError('future account')
    a,b=book['candidate']['events'],book['baseline']['events']
    n=row.get('reviewed',0)
    changes=[]
    for j in range(n,len(a)-HORIZON+1,HORIZON):
        r=outcome(a[j:j+HORIZON],b[j:j+HORIZON])
        status='待复核' if r['passed'] else '暂停'
        reason='独立观察通过，待人工复核' if r['passed'] else (
            '有效分歧不足，封存本轮' if r['differences']<MIN_DIVERGENCES else '独立收益或回撤未达标')
        row.update(reviewed=j+HORIZON,status=status,reason=reason,feedback=r['reward'])
        changes.append(dict(id=row['id'],date=day,status=status,reason=reason,metrics=r))
        if not r['passed']:
            break
    return changes


def review(root=OUT,stop=None):
    day=store.now_local().date().isoformat()
    with store.file_lock(root/'lab.lock'):
        state=load(root)
        if not state['rounds']:
            raise ValueError('no registered round')
        changes=[]
        errors=[]
        for row in state['records']:
            if row['status'] not in ACTIVE:
                continue
            key=row['id']
            if stop:
                if key==stop:
                    row.update(status='暂停',reason='管理员已停止旁路，历史封存')
                    changes.append(dict(id=key,date=day,status='暂停',reason=row['reason']))
                continue
            path=root/'books'/(key+'.json')
            if not path.is_file():
                if (root/'started'/key).exists():
                    errors.append(key)
                continue
            try:
                changes.extend(review_one(row,read(path),day))
            except (OSError,ValueError,TypeError,KeyError,IndexError):
                errors.append(key)
        if stop and not changes:
            raise ValueError('strategy is not active')
        state['actions'].extend(changes)
        project(state,day,root)
    if changes:
        lane.run(True,root)
    print(day,'reviewed',len(changes),'errors',errors)
    return int(bool(errors))


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--stop',help='stop a specific paper account and preserve both books')
    raise SystemExit(review(stop=parser.parse_args().stop))
