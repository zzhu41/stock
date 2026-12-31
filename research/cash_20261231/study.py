"""Decision-time portfolio veto. Offline only, no signal/account writes."""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import csv
import numpy as np

from v12_live.constants import ASSETS, BENCHMARK, CASH
from v10_live.policy import Snapshot
from v13.engine import Book,allocate
from v13.forward import load_journal
from research.adaptive_20261231 import study
from research.adaptive_20261231.model import Model, Rule
from research.dynamic_20261216 import engine as e, analysis

A, OTHER = ASSETS[:7], ASSETS[7:10]
OUT = Path(__file__).parent
FLAT = 'CNY'
START = '2026-09-29'


def table(name,rows):
    with (OUT/name).open('w',newline='') as f:
        w = csv.DictWriter(f,list(dict.fromkeys(k for r in rows for k in r)),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def breadth(d,i):
    def ready(c):
        return d.informed(i,c) and all(isfinite(d.value(i,c,k)) for k in ('mom5','mom20','mom60'))
    a = [c for c in A if ready(c)]
    b = [c for c in OTHER if ready(c)]
    def mom(c,n):
        return d.value(i,c,'mom'+str(n))
    weak = [c for c in a if max(mom(c,20),mom(c,60))<=0]
    leaders = [c for c in b if min(mom(c,20),mom(c,60),d.score(i,c))>0]
    fast = [c for c in b if min(mom(c,5),mom(c,20),d.score(i,c))>0]
    ma = d.value(i,BENCHMARK,'ma180')
    return dict(valid=BENCHMARK in a and len(a)>=2 and bool(b) and isfinite(ma),
                bench_ma180=ma,domestic=len(a),weak=len(weak),alternatives=len(b),
                rising=sum(mom(c,20)>0 for c in a),other_weak=sum(max(mom(c,20),mom(c,60))<=0 for c in b),
                leaders=','.join(leaders),fast_leaders=','.join(fast))


@dataclass
class Gate:
    mode: str = 'breadth'
    off: bool = False
    count: int = 0

    def step(self,x):
        if self.mode=='base':
            return False
        if not x['valid']:
            self.count = 0
            return self.off
        broad = x['weak']*2>x['domestic']
        leader = x['fast_leaders'] if self.mode=='fast' else x['leaders']
        outside = not leader
        if self.mode=='all_down':
            outside = x['other_weak']==x['alternatives']
        if self.mode=='domestic':
            outside = True
        red = x['bench_ma180']<=0 and broad and outside
        if red:
            self.off,self.count = True,0
        elif self.off:
            recovery = (x['bench_ma180']>0 or 2*x['rising']>x['domestic'] or
                        (self.mode!='domestic' and bool(leader)))
            self.count = self.count+1 if recovery else 0
            if self.count >= (1 if self.mode=='quick' else 2):
                self.off,self.count = False,0
        return self.off


class Veto(Model):
    def __init__(self,d,cfg,kind,scale=1.):
        base,mode = kind
        super().__init__(d,cfg,'size_weak')
        if base=='R2':
            self.rule = Rule()
        self.kind = kind
        self.gate = Gate(mode)
        self.pending = False

    def decision(self,i,state):
        s = i-self.config['lag']
        off = self.gate.step(self.data.days[s])
        if off or self.pending:
            self.pending = state.holding != CASH
            self.rotation.clear()
            return CASH,(0.,),dict(reason='flat',panic=False,crash=False,
                interrupted=state.holding not in (None,CASH) and i<state.lock_until,
                confirm=self.gate.count)
        return super().decision(i,state)

    def filled(self,state,code,price,info,i):
        super().filled(state,code,price,info,i)
        self.pending = False


class Marks:
    def __init__(self,marks):
        self.marks = marks

    def price(self,i,c):
        return 1. if c==FLAT else self.marks.price(i,c)


def risk(book):
    return 0. if FLAT in book.units else book.risk_weight()


def execute(m,steps,clock):
    # CASH is only the policy's no-risk state. Translate explicit vetoes into
    # literal cash here. Partial allocations and normal money fund stay 511880.
    trade,close,_ = m.marks(clock)
    trade,close = Marks(trade),Marks(close)
    book = Book()
    book.units = {FLAT:1.}
    book.marks = {FLAT:1.}
    output = []
    for j,s in enumerate(steps):
        prev = risk(book)
        nav = book.nav
        book.mark(trade,s.i)
        now = risk(book)
        w = s.weights[0]
        held = FLAT in book.units
        target_flat = s.info['reason']=='flat'
        change = s.previous!=s.target or held!=target_flat
        turnover = 0.
        if w is not None and (change or abs(w-(now if clock=='close' else prev))>=.10):
            dest = {FLAT:1.} if target_flat else allocate(s.target,w)
            ok,amount,_ = book.trade(trade,s.i,dest,0.)
            if ok:
                # Any real ETF leg is charged, currency itself has no commission.
                turnover = amount-abs(int(held)-int(target_flat))
            if (not ok)!=s.blocked:
                raise AssertionError('settlement mismatch')
        if clock=='open':
            book.mark(close,s.i)
        if s.switched and target_flat:
            assert FLAT in book.units
        output.append(dict(date=s.date,signal=s.signal,position=FLAT if FLAT in book.units else s.holding,
            reason=s.info['reason'],flat=FLAT in book.units,blocked=s.blocked,
            interrupted=bool(s.info.get('interrupted') and s.switched),
            gross=book.nav/nav-1,turnover=turnover,risk=risk(book)))
    return output


def returns(rows,bp):
    return np.array([(1+r['gross'])*(1-(bp/1e4)*r['turnover']*int(j!=0))-1
                     for j,r in enumerate(rows)])


def windows(rows,base,r):
    indices = [i for i,x in enumerate(rows) if x['flat'] and x['reason']=='flat']
    for i in indices:
        if i-1 in indices:
            continue
        end = next((k for k in range(i+1,len(rows)) if not rows[k]['flat']),len(rows))
        sl = slice(i,end+1)
        yield dict(start=rows[i]['date'],trigger=rows[i]['signal'],
                   restore=rows[end]['date'] if end<len(rows) else 'open',
                   flat_marks=end-i,break_lock=rows[i]['interrupted'],
                   base_return=np.prod(1+base[sl])-1,filtered_return=np.prod(1+r[sl])-1)


def run():
    m = study.market()
    m.d.days = [breadth(m.d,i) for i in range(len(m.dates))]
    info = []
    episodes = []
    summary = []
    live = load_journal()
    assert live['date']=='2026-12-31'
    latest = live['account_states']['shadow_v12_r2.json']['last_decision']['diagnostics']['indicators']
    snapshot = breadth(Snapshot(latest,0,False),0)
    signals = []
    gates = {name:Gate(name) for name in ('breadth','quick','all_down','fast','domestic')}
    for day,x in [(day,x) for day,x in zip(m.dates,m.d.days) if day>=START]+[(live['date'],snapshot)]:
        signals.append(dict(day=day,source='intraday' if day==live['date'] else 'close',
                            **x,**{'flat_'+k:g.step(x) for k,g in gates.items()}))
    table('signals.csv',signals)
    for start in (START,e.START):
        recent = start==START
        for clock in e.CLOCKS:
            for strategy in ('R2','size_weak'):
                for mode in ('base','breadth','quick','all_down','fast','domestic'):
                    steps = e.decisions(m,clock,(strategy,mode),start,factory=Veto)
                    rows = execute(m,steps,clock)
                    r11 = returns(rows,11)
                    if mode=='base':
                        base = r11
                        orig = e.replay(m,clock,steps)
                        np.testing.assert_allclose(orig['gross'],[x['gross'] for x in rows],atol=1e-12,rtol=0)
                        np.testing.assert_allclose(orig['turnover'][1 if clock=='close' or not recent else 2:],
                            [x['turnover'] for x in rows][1 if clock=='close' or not recent else 2:],atol=1e-12,rtol=0)
                    if recent:
                        if mode in ('base','breadth','quick'):
                            nav = np.cumprod(1+r11)
                            info.extend(dict(strategy=strategy,mode=mode,clock=clock,**x,nav11=v)
                                        for x,v in zip(rows,nav))
                        if mode!='base':
                            episodes.extend(dict(strategy=strategy,mode=mode,clock=clock,**x)
                                            for x in windows(rows,base,r11))
                    dates = [x['date'] for x in rows]
                    periods = {'post':slice(None)} if recent else {
                        'frozen':slice(0,dates.index('2026-09-24')+1),
                        '2014-23':analysis.span(dates,2014,2023),
                        '2024-25':analysis.span(dates,2024,2025),
                        '2026':analysis.span(dates,2026,2026)}
                    for bp in (1,11):
                        r = returns(rows,bp)
                        for period,sl in periods.items():
                            selected = rows[sl]
                            summary.append(dict(strategy=strategy,mode=mode,clock=clock,bp=bp,period=period,
                                **analysis.metrics(r[sl]),flat_marks=sum(x['flat'] and x['reason']=='flat' for x in selected),
                                breaks=sum(x['interrupted'] for x in selected),
                                trades=sum(x['turnover']>0 for x in selected),
                                exposure=np.mean([x['risk'] for x in selected])))
    table('comparison.csv',summary)
    table('episodes.csv',episodes)
    table('daily.csv',info)


if __name__=='__main__':
    run()
