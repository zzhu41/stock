"""Fixed-budget replay of three research processes on known, non-independent data.

A research task is choosing a challenger for the following year. Four trials
per year, selection from trailing returns only. Each shadow continues from
2014. No splicing between shadow portfolios and no portfolio performance claim.
"""
from itertools import permutations
import json
import numpy as np
from research.guard_20261231.study import OUT, table

FAMILIES = {
    'gate': ('', [[g+s for s in (('', '_caps','_check','_size') if g!='strict'
                     else ('','_caps','_caps_check','_size'))]
                   for g in ('strict','local','outside','both')]),
    'exit': ('second_', [[g+'_'+s for s in ('triple','pair','hot','trial')]
                         for g in ('strict','sync','pressure','unanimous')])}
FAMILIES['gate'][1][0][0] = 'quick'
CLOCKS = [('close',1),('close',11),('open',11)]
YEARS = tuple(range(2018,2026))


def metrics(r):
    lognav = np.cumsum(np.log1p(r))
    dd = 1.-np.exp(np.min(lognav-np.maximum.accumulate(np.r_[0.,lognav])[1:]))
    return 244*lognav[-1]/len(r), dd


def measures(paths,sl,name):
    growth,draw = [],[]
    for k in range(len(CLOCKS)):
        g,d = metrics(paths[name][k][sl])
        g0,d0 = metrics(paths['R2'][k][sl])
        growth.append(g-g0)
        draw.append(d0-d)
    scores = [min(growth)+min(draw),min(growth),min(draw)]
    return dict(scores=scores,net=growth[-1],draw=draw[-1])


def history(panel):
    prefix,models = FAMILIES[panel]
    paths = {}
    with np.load(OUT/(prefix+'paths.npz'),allow_pickle=False) as z:
        dates = z['history_dates']
        for name in ['R2']+sum(models,[]):
            data = []
            for clock,bp in CLOCKS:
                key = 'history_'+clock+'_'+name
                f = 1-z[key+'_turnover']*bp/1e4
                f[0] = 1.
                data.append((1+z[key+'_gross'])*f-1)
            paths[name] = data
    return dates,paths


def task_scores(panel):
    dates,paths = history(panel)
    years = np.array([int(d[:4]) for d in dates])
    def evaluate(a,b):
        ix = (years>=a)&(years<=b)
        return {name:measures(paths,ix,name) for name in paths if name!='R2'}
    return {year:(evaluate(year-3,year-1),evaluate(year,year)) for year in YEARS}


def experiment(panel,method,order,tasks):
    # Version 1 changes the proposal order using earlier realised online results.
    # Version 2 also updates which historical criterion ranks its proposals.
    pool = FAMILIES[panel][1]
    total = np.zeros(4)
    n = np.zeros(4)
    evaluator = np.zeros(3)
    rounds = []
    for j,year in enumerate(YEARS):
        if year not in tasks:
            break
        train = tasks[year][0]
        variants = [(k+j)%4 for k in order]
        if j and method!='fixed':
            for arm in range(4):
                if arm!=j%4:  # rotate one exploration slot
                    variants[arm] = int(np.argmax(total/(1+n)))
        names = [pool[k][v] for k,v in enumerate(variants)]
        assert len(set(names))==4
        nominees = [max(names,key=lambda x:train[x]['scores'][k]) for k in range(3)]
        rank = int(np.argmax(evaluator)) if method=='meta' else 0
        chosen = nominees[rank]
        # Selection is now fixed. Reveal the completed year's results only for
        # the four proposed candidates, never for the other twelve.
        test = {x:tasks[year][1][x] for x in names}
        actual = test[chosen]
        rounds.append(dict(panel=panel,method=method,order=''.join(map(str,order)),year=year,
            tested='|'.join(names),ranker=('balanced','growth','drawdown')[rank],chosen=chosen,
            train=train[chosen]['scores'][0],score=actual['scores'][0],
            open_log_excess=actual['net'],open_dd_reduction=actual['draw'],
            kept=bool(train[chosen]['scores'][0]>1e-12),learned_opportunities=len(set(nominees))))
        for v,name in zip(variants,names):
            total[v] += test[name]['scores'][0]
            n[v] += 1
        # Reward the researcher's ranking rules relative to the fixed rule.
        evaluator += np.array([test[x]['scores'][0] for x in nominees])-test[nominees[0]]['scores'][0]
    return rounds


def main():
    trace,results = [],[]
    for panel in FAMILIES:
        tasks = task_scores(panel)
        for method in ('fixed','memory','meta'):
            runs = [experiment(panel,method,order,tasks) for order in permutations(range(4))]
            rows = sum(runs,[])
            trace.extend(rows)
            results.append(dict(panel=panel,method=method,fixed_budget=4,years=len(YEARS),
              mean_score=np.mean([x['score'] for x in rows]),
              positive=np.mean([x['score']>0 for x in rows]),
              mean_open_log_excess=np.mean([x['open_log_excess'] for x in rows]),
              mean_open_dd_reduction=np.mean([x['open_dd_reduction'] for x in rows]),
              pass_training=np.mean([x['kept'] for x in rows]),
              with_fallback=np.mean([x['score'] if x['kept'] else 0. for x in rows]),
              changed=np.mean([x['ranker']!='balanced' for x in rows])))
    table('researcher.csv',results)
    table('research_trace.csv',trace)
    print(json.dumps(results,indent=2))


if __name__=='__main__':
    main()
