"""Run offline with python3.8 -B -m research.adaptive_20261231.study"""
import csv
from pathlib import Path
from collections import Counter
import numpy as np

from research.v12_review_20261231 import review
from research.dynamic_20261216 import engine as e, analysis
from .model import Model, FIRST_STAGE, JOINT, context, enrich

OUT = Path(__file__).parent


def table(name, rows):
    with (OUT/name).open('w',newline='') as fp:
        w = csv.DictWriter(fp, list(dict.fromkeys(k for r in rows for k in r)),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def market(end=review.END):
    bundle,seed,ext = review.inputs(end)
    m = review.StudyMarket(bundle,seed,ext)
    state = review.data._read_state(review.data.CACHE_DIR/'completed.json',seed)
    bars = {c:[(day,x,v) for day,_,x,v in a['tr'] if day<=end]
            for c,a in state['assets'].items()}
    enrich(m,seed,bars)
    return m


def scenarios(m,start,clock):
    base = e.decisions(m,clock,0,start)
    yield 'R2',base,e.replay(m,clock,base)
    for name in FIRST_STAGE:
        steps = e.decisions(m,clock,name,start,factory=Model)
        path = e.replay(m,clock,steps)
        yield name,steps,path
        if name=='joint':
            yield 'no_band',steps,e.replay(m,clock,steps,band=0.)
            # Same entry/exit sequence, constant weight calibrated AFTER the run.
            use = [s.holding not in (None,e.CASH) for s in steps]
            w = float(np.mean(path['weight'][use]))
            yield 'same_trades_fixed',steps,e.replay(m,clock,steps,fixed=w)
            use_base = np.mean([s.holding not in (None,e.CASH) for s in base])
            w0 = min(1.,float(path['weight'].mean()/use_base))
            yield 'R2_fixed',base,e.replay(m,clock,base,fixed=w0)


def run():
    m = market()
    rows,signals,events,checks = [],[],[],[]
    with (review.OUT/'comparison.csv').open() as fp:
        old = {(a['period'],a['clock'],int(a['bp'])):a for a in csv.DictReader(fp) if a['model']=='R2'}
    for start in (review.START,e.START):
        post = start==review.START
        for clock in e.CLOCKS:
            for name,steps,path in scenarios(m,start,clock):
                dates = [s.date for s in steps]
                periods = {'post':slice(None)} if post else {
                    'dev':analysis.span(dates,2014,2023),'2024-25':analysis.span(dates,2024,2025),
                    '2026':analysis.span(dates,2026,2026),'full':slice(None),
                    'frozen':slice(0,dates.index('2026-09-24')+1)}
                if name in ('R2','joint') and clock=='close':
                    for j,s in enumerate(steps):
                        if not s.holding or s.holding==e.CASH:
                            continue
                        row = dict(model=name,period='post' if post else 'continuous',day=s.date,
                                   target=s.holding,reason=s.info['reason'],filled=int(path['filled'][j]),
                                   desired=s.weights[0],actual=path['weight'][j],
                                   **context(m.d,s.i,s.holding,JOINT))
                        for key in ('ma250','ma500','pct500','mom5','risk5','volume_ratio','vol_fence'):
                            row[key] = m.d.value(s.i,s.holding,key)
                        if post:
                            signals.append(row)
                        if s.switched and s.info['crash']:
                            events.append(row)
                for bp in (1,11):
                    ret = e.net(path,bp)
                    for period,sl in periods.items():
                        subset = steps[sl]
                        count = Counter(s.info['reason'] for s,f in zip(subset,path['filled'][sl]) if f)
                        stats = analysis.metrics(ret[sl])
                        if name=='R2':
                            ref = old[period,clock,bp]
                            for k in ('total','mdd','worst'):
                                np.testing.assert_allclose(stats[k],float(ref[k]),atol=1e-11,rtol=0)
                        rows.append(dict(model=name,period=period,clock=clock,bp=bp,
                              start=dates[sl][0],end=dates[sl][-1],**stats,
                              exposure=float(path['weight'][sl].mean()),dips=count['dip_entry'],
                              top=count['heat_reversal'],weak=count['weak_trend'],
                              profit=count['rebound_cap'],loss=count['persistent_loss'],
                              orders=int(sum(path['filled'][sl])),blocked=int(sum(path['blocked'][sl]))))
                    if name in ('R2','joint') and bp==11 and clock=='open':
                        if name=='R2':
                            baseline=ret
                        else:
                            checks.extend(concentration(dates,baseline,ret,periods))
    table('summary.csv',rows)
    table('post.csv',signals)
    table('events.csv',events)
    table('concentration.csv',checks)


def concentration(dates,base,candidate,periods):
    delta = np.log1p(candidate)-np.log1p(base)
    for period,sl in periods.items():
        x = delta[sl]
        largest = np.argsort(-x)[:2]
        yield dict(period=period,relative_nav=np.expm1(x.sum()),best_day=dates[sl][largest[0]],
                   second_day=dates[sl][largest[1]],without_best_two=np.expm1(x.sum()-x[largest].sum()))


if __name__=='__main__':
    run()
