"""Second-stage exploratory diagnostics. Preserve the first run in summary.csv."""
import numpy as np
from dataclasses import replace
from .study import market,table,review,e,analysis,Model,context
from .model import RULES

EXTRA = ('size','trail','unclipped','size_weak','overlay','size250','size400',
         'size600','pool_panic','pool_entry','pooled')


def replay(m,start,clock):
    base = e.decisions(m,clock,0,start)
    ref = e.replay(m,clock,base)
    yield 'R2',base,ref
    for name in EXTRA:
        steps = e.decisions(m,clock,name,start,factory=Model)
        if name.startswith('size'):
            assert [s.holding for s in steps]==[s.holding for s in base]
        path = e.replay(m,clock,steps)
        yield name,steps,path
        if name=='size':
            yield 'size_no_band',steps,e.replay(m,clock,steps,band=0.)
            # Ex-post control. Constant target through the dip, no bounce add-on.
            active = np.array([s.info['crash'] or s.info.get('protected',False) for s in steps])
            avg = float(path['weight'][active].mean())
            matched = [replace(s,weights=(avg,)) if flag else s for s,flag in zip(steps,active)]
            yield 'fixed_dip_expost',matched,e.replay(m,clock,matched)


def run():
    m = market()
    results, post, trades, diagnostics = [],[],[],[]
    for start in (review.START,e.START):
        recent = start==review.START
        for clock in e.CLOCKS:
            for name,steps,path in replay(m,start,clock):
                dates = [s.date for s in steps]
                periods = {'post':slice(None)} if recent else {
                    'dev':analysis.span(dates,2014,2023),'2024-25':analysis.span(dates,2024,2025),
                    '2026':analysis.span(dates,2026,2026),'full':slice(None),
                    'frozen':slice(0,dates.index('2026-09-24')+1)}
                if recent and name in ('R2','size','size_weak','overlay','pooled'):
                    for j,s in enumerate(steps):
                        post.append(dict(model=name,clock=clock,date=s.date,signal=s.signal,
                            holding=s.holding,reason=s.info['reason'],desired=s.weights[0],
                            filled=int(path['filled'][j]),weight=path['weight'][j],
                            nav11=np.prod(1+e.net(path,11)[:j+1])))
                if name=='size' and clock=='close':
                    for s in steps:
                        if s.switched and s.info['crash']:
                            trades.append(dict(period='post' if recent else 'continuous',date=s.date,
                                code=s.holding,ma250=m.d.value(s.i,s.holding,'ma250'),
                                ma500=m.d.value(s.i,s.holding,'ma500'),initial=s.weights[0],
                                **context(m.d,s.i,s.holding,RULES[name])))
                for bp in (1,11):
                    r = e.net(path,bp)
                    if name=='R2':
                        if bp==11:
                            baseline = r
                    elif bp==11 and name in ('size','size_weak','overlay','pooled'):
                        from .study import concentration
                        diagnostics.extend(dict(model=name,clock=clock,**row) for row in
                                           concentration(dates,baseline,r,periods))
                    for key,sl in periods.items():
                        results.append(dict(model=name,clock=clock,bp=bp,period=key,
                            **analysis.metrics(r[sl]),orders=int(path['filled'][sl].sum()),
                            exposure=float(path['weight'][sl].mean()),
                            panics=sum(s.info['panic'] for s in steps[sl]),
                            dips=sum(s.switched and s.info['crash'] for s in steps[sl]),
                            trims=sum(bool(f) and s.info['reason']=='heat_reversal'
                                      for s,f in zip(steps[sl],path['filled'][sl]))))
    table('followup.csv',results)
    table('weights.csv',post)
    table('initial.csv',trades)
    table('dependence.csv',diagnostics)


if __name__=='__main__':
    run()
