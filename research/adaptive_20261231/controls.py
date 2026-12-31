"""Additional exploratory risk-scaling and exposure controls."""
from dataclasses import replace
from math import log1p,sqrt
import numpy as np
from .model import Model,context
from .study import e,review,analysis,market,table


class Panel(Model):
    def __init__(self,d,cfg,kind,scale=1.):
        spec = {'market':'size_weak','no_heat':'size_weak','trim_only':'trail'}[kind]
        cfg = dict(cfg,overheat=(cfg['overheat'] if kind=='trim_only' else float('inf')))
        super().__init__(d,cfg,spec)
        self.kind = kind
        self.config = cfg

    def emergency(self,s,state):
        if self.kind!='market':
            return super().emergency(s,state)
        c,d = state.holding,self.data
        if not d.informed(s,c):
            return False
        state.asset_peak = max(state.asset_peak,d.price(s,c))
        sigma = max(d.value(s,c,'vol20'),d.value(s,c,'pool_year'))
        return sigma>0 and d.value(s,c,'ret1')<=-self.config['panic']*sigma

    def crash_candidate(self,s,i,state,can_sell,ranked):
        if self.kind!='market':
            return super().crash_candidate(s,i,state,can_sell,ranked)
        if not can_sell:
            return None
        d = self.data
        for c in ranked:
            if c==state.holding or c not in self.trade_pool:
                continue
            ctx = context(d,s,c,self.rule)
            scale = d.value(s,c,'pool_year')
            gap = -log1p(d.value(s,c,'ma250'))
            fall = -log1p(d.value(s,c,'mom5'))
            unit = sqrt(249*499/(6*250))*scale
            if (scale>0 and ctx['slow']<0 and gap>unit and
                    fall>=sqrt(5)*scale*(1 if ctx['exceptional'] else 2)):
                self.new_strength = 1.
                return c
        return None


def controls(m,start,clock):
    base = e.decisions(m,clock,0,start)
    steps = e.decisions(m,clock,'size_weak',start,factory=Model)
    path = e.replay(m,clock,steps)
    yield 'size_weak',steps,path
    yield 'size_weak_no_band',steps,e.replay(m,clock,steps,band=0.)
    risk = np.mean([s.holding not in (e.CASH,None) for s in base])
    target = min(1.,path['weight'].mean()/risk)
    yield 'fixed_risk',base,e.replay(m,clock,base,fixed=target)
    flags = np.array([s.info['crash'] or s.info.get('protected',False) for s in steps])
    avg = float(path['weight'][flags].mean())
    same = [replace(s,weights=(avg,)) if flag else s for s,flag in zip(steps,flags)]
    yield 'fixed_dip_weak',same,e.replay(m,clock,same)
    for name in ('trim_only','no_heat','market'):
        x = e.decisions(m,clock,name,start,factory=Panel)
        yield name,x,e.replay(m,clock,x)
        if name=='market':
            yield 'market_no_band',x,e.replay(m,clock,x,band=0.)


def run():
    m = market()
    rows = []
    for start in (review.START,e.START):
        for clock in e.CLOCKS:
            for name,steps,path in controls(m,start,clock):
                dates = [s.date for s in steps]
                periods = {'post':slice(None)} if start==review.START else {
                    'dev':analysis.span(dates,2014,2023),'2024-25':analysis.span(dates,2024,2025),
                    '2026':analysis.span(dates,2026,2026),'full':slice(None),
                    'frozen':slice(0,dates.index('2026-09-24')+1)}
                for bp in (1,11):
                    r = e.net(path,bp)
                    for key,sl in periods.items():
                        rows.append(dict(model=name,clock=clock,bp=bp,period=key,
                            **analysis.metrics(r[sl]),orders=int(path['filled'][sl].sum()),
                            exposure=float(path['weight'][sl].mean()),
                            panics=sum(s.info['panic'] for s in steps[sl]),
                            dips=sum(s.switched and s.info['crash'] for s in steps[sl]),
                            trims=sum(bool(f) and s.info['reason']=='heat_reversal'
                                      for s,f in zip(steps[sl],path['filled'][sl]))))
    table('controls.csv',rows)


if __name__=='__main__':
    run()
