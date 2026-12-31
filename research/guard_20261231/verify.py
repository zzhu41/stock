"""Check the immutable benchmark and report paired intervals without selection adjustment."""
from dataclasses import asdict
import numpy as np
import csv

import web_v12
from .study import CONFIG,OUT,table
from .second import SECOND
from .third import THIRD
from .fourth import FOURTH

def extract(z,model,clock,bp,n):
    key='history_'+clock+'_'+model
    cost = z[key+'_turnover'][:n]*bp/1e4
    cost[0] = 0.
    return np.log1p(z[key+'_gross'][:n])+np.log1p(-cost)


def scores(x):
    path = np.cumsum(x,axis=1)
    peak = np.maximum.accumulate(np.maximum(path,0),axis=1)
    return np.expm1(path[:,-1]*244/x.shape[1]),1-np.exp((path-peak).min(axis=1))


def compare():
    history = web_v12.export_versions()['v12-r2']
    n = len(history['daily'])
    all_rows = {}
    thresholds = {}
    for prefix,rules in [('',CONFIG),('second_',SECOND),('third_',THIRD),('fourth_',FOURTH)]:
        with (OUT/(prefix+'summary.csv')).open() as f:
            rows = {(r['model'],r['clock'],int(r['bp'])):r for r in csv.DictReader(f) if r['period']=='frozen'}
        with np.load(OUT/(prefix+'paths.npz'),allow_pickle=False) as z:
            assert list(z['history_dates'][:n])==[x[0] for x in history['daily']]
            assert list(z['history_close_R2_pos'][:n])==[x[2] for x in history['daily']]
            np.testing.assert_allclose(extract(z,'R2','close',1,n),np.log1p(history['daily_returns']),atol=1e-12,rtol=0)
        for name,spec in rules.items():
            record=dict(name=name,**asdict(spec))
            failures=[]
            for clock,bp in [('close',1),('close',11),('open',11),('lag',11)]:
                key = clock+str(bp)
                ref,cur = rows['R2',clock,bp],rows[name,clock,bp]
                g,dd = float(cur['cagr']),float(cur['mdd'])
                record[key+'_growth']=g
                record[key+'_drawdown']=dd
                if clock=='lag':
                    continue
                min_g,max_dd = (.5,.18) if bp==1 else (.95*float(ref['cagr']),float(ref['mdd']))
                thresholds[key]=[min_g,max_dd]
                if g<min_g:
                    failures.append(key+'_growth')
                if dd>max_dd+1e-12:
                    failures.append(key+'_drawdown')
            record['failures']='|'.join(failures)
            if name in all_rows:
                assert all_rows[name]==record
            all_rows[name]=record
    table('registry.csv',list(all_rows.values()))
    passed=[k for k,r in all_rows.items() if not r['failures']]
    print(len(all_rows),passed,thresholds)
    bootstrap=[]
    with np.load(OUT/'fourth_paths.npz',allow_pickle=False) as z:
        for name in ('base_sqrt','shock_sqrt','strict_sqrt'):
            for clock,bp in [('close',1),('close',11),('open',11)]:
                a=extract(z,'R2',clock,bp,n)
                b=extract(z,name,clock,bp,n)
                for size in (20,60):
                    rng=np.random.default_rng(20261231)
                    diffs=[]
                    for rep in range(20):
                        idx=(rng.integers(n,size=(50,(n+size-1)//size,1))+np.arange(size))%n
                        idx=idx.reshape(50,-1)[:,:n]
                        g,d=scores(a[idx])
                        h,e=scores(b[idx])
                        diffs.append(np.stack([h-g,d-e],axis=1))
                    low,high=np.quantile(np.concatenate(diffs),[.025,.975],axis=0)
                    bootstrap.append(dict(name=name,clock=clock,bp=bp,block=size,
                        growth_lo=low[0],growth_hi=high[0],dd_improvement_lo=low[1],dd_improvement_hi=high[1]))
    table('uncertainty.csv',bootstrap)


if __name__=='__main__':
    compare()
