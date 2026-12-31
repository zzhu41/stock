"""Local, historical comparison of cash gates and risk-based limits."""
from dataclasses import dataclass,replace
from math import isfinite,log1p,sqrt
from pathlib import Path
import csv
import numpy as np
from research.cash_20261231 import study as cash
from research.adaptive_20261231.model import Rule, Model
from research.dynamic_20261216 import engine as e, analysis
from v12_live.constants import BENCHMARK, CASH

OUT = Path(__file__).parent
END = '2026-09-24'


def table(name,rows):
    with (OUT/name).open('w',newline='') as f:
        w=csv.DictWriter(f,list(dict.fromkeys(k for r in rows for k in r)),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


@dataclass(frozen=True)
class Spec:
    gate: str = 'strict'
    confirm: bool = False
    hot: bool = False
    weak: bool = False
    size: bool = False
    old_weak: bool = False
    scale: float = 1.
    triple: bool = False
    handoff: bool = False
    volatility: str = ''


BOTH = Spec(hot=True,weak=True)
CONFIG = dict(R2=Spec('base'),quick=Spec(),prior=Spec(size=True,old_weak=True),
              heat_only=Spec('base',hot=True),weak_only=Spec('base',weak=True),
              caps_only=replace(BOTH,gate='base'),
              strict_check=Spec(confirm=True),strict_caps=BOTH,
              strict_caps_check=replace(BOTH,confirm=True),
              strict_size=replace(BOTH,confirm=True,size=True))
for gate in ('outside','local','both'):
    # Separate the gate contribution and the cost of the two position limits.
    CONFIG[gate] = Spec(gate)
    CONFIG[gate+'_caps'] = replace(BOTH,gate=gate)
    CONFIG[gate+'_check'] = replace(BOTH,gate=gate,confirm=True)
    CONFIG[gate+'_size'] = replace(BOTH,gate=gate,confirm=True,size=True)


def market(end=None):
    m = cash.study.market(end) if end else cash.study.market()
    d = m.d
    d.days = []
    for s in range(len(m.dates)):
        x = cash.breadth(d,s)
        # A tiny tolerance treats 2e-16 from TR chaining as flat.
        x['rebound'] = any(d.informed(s,c) and min(d.value(s,c,'mom5'),d.value(s,c,'mom20'))>1e-12
                           for c in cash.OTHER)
        x['green5'] = sum(d.informed(s,c) and d.value(s,c,'mom5')>1e-12 for c in cash.A)
        x['green_ma5'] = sum(d.informed(s,c) and d.value(s,c,'ma5')>1e-12 for c in cash.A+cash.OTHER)
        x['up_others'] = sum(d.informed(s,c) and d.value(s,c,'mom5')>1e-12 for c in cash.OTHER)
        universe = [c for c in cash.A+cash.OTHER if d.informed(s,c)]
        x['below'] = all(d.value(s,c,'ma20')<0 for c in universe)
        x['loss'] = all(d.value(s,c,'mom20')<=0 for c in universe)
        x['shock'] = all(2*sum(d.informed(s,c) and d.value(s,c,'shock')>=1 for c in group)>count
                         for group,count in ((cash.A,x['domestic']),(cash.OTHER,x['alternatives'])))
        d.days.append(x)
    return m


def signal(spec,x):
    """Return veto, release permission. Insufficient breadth retains existing state."""
    if spec.gate=='base':
        return False,True
    if not x['valid']:
        return False,False
    outside = bool(x['leaders']) or (spec.gate in ('outside','both') and x['rebound'])
    fast = spec.gate in ('local','both') and x['green5']*2>x['domestic']
    veto = (x['bench_ma180']<=0 and x['weak']*2>x['domestic'] and not outside and not fast)
    resume = x['bench_ma180']>0 or x['rising']*2>x['domestic'] or outside or fast
    if spec.gate in ('sync','unanimous','pressure'):
        clear = (x['green5']*2>x['domestic'] or x['up_others']*2>x['alternatives'])
        if spec.gate=='unanimous':
            clear = x['green_ma5']>0
        if spec.gate=='pressure':
            clear = x['green_ma5']*2>x['domestic']+x['alternatives']
        veto = veto and not clear
        resume = resume or clear
    if spec.gate in ('below','loss','shock'):
        veto = veto and x[spec.gate]
        resume = resume or not x[spec.gate]
    return veto,resume


def qualifies(d,s,c):
    return (d.informed(s,c) and d.value(s,c,'mom20')>1e-12 and
            (d.score(s,c)>0 or d.value(s,c,'mom5')>1e-12))


def cap(spec,z,ma5,bull,mom60,mom20,score,sigma):
    w = 1.
    if spec.hot and ma5<0 and z>2*spec.scale:
        w = 2*spec.scale/z
    if spec.weak and not bull and mom60<0 and min(mom20,score)<=0:
        deficit = -log1p(mom60)/(sqrt(60)*sigma*spec.scale)
        w = min(w,1/(1+deficit))
    return w


class Guard(Model):
    entry_limit = 1.
    def __init__(self,data,cfg,kind,scale=1.):
        super().__init__(data,cfg,'size_weak')
        self.kind = kind
        self.spec = CONFIG[kind]
        self.rule = Rule(size=self.spec.size,weak=self.spec.old_weak)
        self.off = self.pending = False

    def flat(self,i,state,reason):
        self.off = True
        self.pending = state.holding!=CASH
        self.rotation.clear()
        return CASH,(0.,),dict(reason='flat',why=reason,panic=False,crash=False,
           interrupted=state.holding not in (None,CASH) and i<state.lock_until)

    def decision(self,i,state):
        s = i-self.config['lag']
        x = self.data.days[s]
        red,resume = signal(self.spec,x)
        if red or self.pending or (self.off and not resume):
            return self.flat(i,state,'red' if red else 'wait')
        c,ws,info = super().decision(i,state)
        if self.off and self.spec.confirm and not qualifies(self.data,s,c):
            return self.flat(i,state,'unconfirmed')
        if not self.spec.confirm:
            self.off = False
        if c not in (None,CASH) and ws[0] is not None and not info['protected'] and not info['crash']:
            if self.spec.triple and max(info['mom20'],info['score'],self.data.value(s,c,'mom60'))<=0:
                # Instrument veto: re-evaluate on next bar without latching market risk.
                return self.single(i,state,'triple')
            if (self.spec.handoff and info['panic'] and c in cash.A and state.holding in cash.A
                    and info['mom5']<=0 and self.data.value(s,c,'ma20')<0):
                return self.single(i,state,'handoff')
            limit = cap(self.spec,info['long_z'],self.data.value(s,c,'ma5'),info['bull'],
                        self.data.value(s,c,'mom60'),info['mom20'],info['score'],info['sigma'])
            if self.spec.volatility:
                dv = self.data.value
                fast,slow = info['sigma'],dv(s,c,'annual_daily')
                trigger = self.spec.volatility
                if (trigger=='all' or (trigger in ('bear','sqrt','entry') and not info['bull']) or
                        (trigger=='weak' and min(info['mom5'],info['mom20'])<0) or
                        (trigger=='cross' and (dv(s,c,'ma180')<0 or info['long_z']>2))):
                    if slow>0:
                        size = min(1., slow/fast)
                        if trigger=='sqrt':
                            size = sqrt(size)
                        if trigger=='entry':
                            if state.holding!=c:
                                info['entry_limit'] = size
                            else:
                                size = self.entry_limit
                        limit = min(limit,size)
                if trigger=='entry' and state.holding==c:
                    limit = min(limit,self.entry_limit)
            if limit<ws[0]:
                ws = (limit,)
                info['reason'] = 'limit'
        return c,ws,info

    def single(self,i,state,why):
        action = self.flat(i,state,why)
        self.off = False
        return action

    def filled(self,state,code,price,info,i):
        super().filled(state,code,price,info,i)
        self.entry_limit = info.get('entry_limit',1.)
        self.pending = False
        self.off = info['reason']=='flat' and info['why'] not in ('triple','handoff')


def worst(dates,r):
    v = np.r_[1.,np.cumprod(1.+r)]
    drops = v/np.maximum.accumulate(v)-1
    j = drops.argmin()
    i = v[:j+1].argmax()
    hi = np.flatnonzero(v[j:]>=v[i])
    return dict(peak=dates[max(i-1,0)],bottom=dates[max(j-1,0)],
                recovered=dates[max(j+hi[0]-1,0)] if hi.size else 'open')


def run(m,models,tag=''):
    summary,periods,windows = [],[],[]
    paths = {}
    for start in (e.START,cash.START):
        recent = start==cash.START
        for clock in e.CLOCKS:
            for name in models:
                steps = e.decisions(m,clock,name,start,factory=Guard)
                rows = cash.execute(m,steps,clock)
                dates = [a['date'] for a in rows]
                label = 'post' if recent else 'history'
                if name=='R2':
                    base = cash.returns(rows,11)
                    paths[label+'_dates'] = np.array(dates)
                paths[label+'_'+clock+'_'+name+'_pos'] = np.array([a['position'] or '' for a in rows])
                for field in ('risk','turnover','interrupted','gross'):
                    paths[label+'_'+clock+'_'+name+'_'+field] = np.array([a[field] for a in rows])
                if recent and name!='R2' and clock=='open':
                    windows.extend(dict(model=name,**x) for x in cash.windows(rows,base,cash.returns(rows,11)))
                cut = None if recent else dates.index(END)+1
                spans = {'post':slice(None)} if recent else {
                    'frozen':slice(0,cut),'dev':analysis.span(dates,2014,2023),
                    '2024-25':analysis.span(dates,2024,2025),
                    '2026_pre':slice(dates.index('2026-01-05'),cut),
                    '2026':analysis.span(dates,2026,2026)}
                for bp in (1,11):
                    r = cash.returns(rows,bp)
                    for period,sl in spans.items():
                        segment = rows[sl]
                        stats = analysis.metrics(r[sl])
                        entry = dict(model=name,clock=clock,bp=bp,period=period,**stats,
                            **worst(dates[sl],r[sl]),exposure=np.mean([v['risk'] for v in segment]),
                            cash=sum(v['flat'] and v['reason']=='flat' for v in segment),
                            interrupts=sum(v['interrupted'] for v in segment),
                            blocks=sum(v['blocked'] for v in segment),
                            trades=sum(v['turnover']>0 for v in segment))
                        (summary if period in ('post','frozen') else periods).append(entry)
    table(tag+'summary.csv',summary)
    table(tag+'periods.csv',periods)
    table(tag+'windows.csv',windows)
    np.savez_compressed(OUT/(tag+'paths.npz'),**paths)


if __name__=='__main__':
    run(market(),CONFIG)
