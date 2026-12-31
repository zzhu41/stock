"""Offline V12-R2 review. From project root: python3.8 -B -m research.v12_review_20261231.review"""
from pathlib import Path
from datetime import date, timedelta
from dataclasses import replace
import csv
import json
import math
import re
import numpy as np

from v13 import data, forward
from v12.reference import CASH, run_reference, DatedValues
from v12_live.constants import ASSETS, FIRST_LIVE_DATE as START
from research.dynamic_20261216 import engine, open_prices, analysis
from research.dynamic_20261216.data import _add_features

OUT = Path(__file__).parent
END, LAST = '2026-12-30', '2026-12-31'
GAP = '2026-12-29'


def save(name, obj):
    (OUT/name).write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)+'\n')


def table(name, rows):
    with (OUT/name).open('w', newline='') as fp:
        w = csv.DictWriter(fp, list(dict.fromkeys(k for r in rows for k in r)), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def audit():
    states = forward.load_journal()['account_states']
    account = states['shadow_v12_r2.json']
    forward.validate_state(account)
    events = [e for e in account['events'] if START <= e['date'] <= LAST]
    days = [e['date'] for e in events]
    d = date.fromisoformat(START)
    expected = []
    while d.isoformat() <= LAST:
        if forward.trading_day(d.isoformat()):
            expected.append(d.isoformat())
        d += timedelta(days=1)
    assert days == [d for d in expected if d != GAP] and GAP in expected
    reasons, warnings = forward._cards(events)
    segments, groups = forward._segments(events, reasons)
    stats = forward._performance(events)
    assert math.isclose(sum(row['contribution'] for row in segments), stats['total_return'])
    identical = []
    for name, a in states.items():
        path = [r for r in a['events'] if START <= r['date'] <= LAST]
        if len(path)==len(events) and all(x[k]==y[k] for x,y in zip(path,events) for k in ('date','to','nav')):
            identical.append(name)
    premium = []
    for day in days:
        head = (forward.SIGNALS/(day+'.txt')).read_text().split('【影子 V12-R2】')[0]
        for code, price, nav, ref in re.findall(r'(?m)^\s*(513100|513120) .*?溢价 .*?现价 ([.\d]+) / 净值 ([.\d]+)@([-\d]+)', head):
            premium.append(dict(day=day, code=code, price=float(price), published=float(nav), ref=ref,
                                spread=float(price)/float(nav)-1))
    later = {(p['code'],p['ref']):p['published'] for p in premium}
    for p in premium:
        val = later.get((p['code'],p['day']))
        if val:
            p['same_date_nav_ex_post'] = val
            p['same_date_spread_ex_post'] = p['price']/val-1
    table('premium.csv', premium)
    # Isolate the opportunity cost of each observed dip, with the same start,
    # end and next target. Include BOTH switches on the actual detour.
    by_day = {e['date']:e for e in events}
    q = {(p['day'],p['code']):p['price'] for p in premium}
    assert len(q)==2*len(events)
    for e in events:
        if (e['date'],e['to']) in q:
            assert q[e['date'],e['to']] == e['mark_raw_price']
    hi,lo = stats['peak_trough_dates']
    breakdown = {}
    for seg in segments:
        a,b = seg['start'],seg['end']
        group = seg['dip_channel'] or '普通'
        z = breakdown.setdefault(group,dict(total=0.,drawdown=0.,rebound=0.))
        z['total'] += seg['contribution']
        for key,left,right in [('drawdown',hi,lo),('rebound',lo,LAST)]:
            if a<right and b>left:
                z[key] += (by_day[min(b,right)]['nav']-by_day[max(a,left)]['nav'])/by_day[left]['nav']
        if seg['dip_channel']:
            old,new = by_day[a]['from'],by_day[b]['to']
            fee = forward.SWITCH_COST
            seg['replaced'] = old
            seg['detour_net'] = (1-fee)*(1+seg['net_return'])-1
            seg['stay_net'] = q[b,old]/q[a,old]*(1-fee*int(old!=new))-1
            seg['edge'] = seg['detour_net']-seg['stay_net']
    assert math.isclose(sum(x['drawdown'] for x in breakdown.values()),stats['max_drawdown'])
    stats['attribution'] = breakdown
    table('segments.csv',segments)
    table('marks.csv',[dict(date=e['date'],holding=e['to'],nav=e['nav']) for e in events])
    metrics = dict(start=START, end=LAST, expected=len(expected), gap=GAP, matched=len(reasons),
                   stats=stats, groups=groups, same_path=identical, entry_warnings=warnings,
                   monitor=forward._watchdog(set(days)))
    return events, segments, metrics


def inputs(end=END):
    """Extend the 12/14 experiment with actual raw opens and estimated actions through 12/30."""
    seed = data._load_seed()
    state = data._read_state(data.CACHE_DIR/'completed.json',seed)
    assert state['last_completed'] >= end
    ext = open_prices._extension()
    bars = {}
    for c in ASSETS:
        asset = state['assets'][c]
        bars[c] = [[d,x,v] for d,_,x,v in asset['tr'] if d<=end]
        raw = []
        for d,o,x,_ in asset['raw']:
            if d<=end:
                act = asset['actions'][d]
                raw.append([d,o,x,act['split_ratio'],act['cash_per_old_share']])
        assert raw[:len(ext['assets'][c])] == ext['assets'][c]
        ext['assets'][c] = raw
    arrays,m,p,_ = data._archive_inputs()
    data._extend(arrays,m,seed,dict(bars=bars),False)
    _add_features(arrays,m,p,seed,bars)
    assert m['dates'][-1]==end
    return (arrays,m,p), seed, ext


class StudyMarket(engine.Market):
    def __init__(self, bundle, seed, ext):
        arrays,meta,self.cfg = bundle
        self.dates = meta['dates']
        self.d = DatedValues(*bundle)
        self.tr = engine.Marks(arrays['features'][:,:,self.d.fields['close']],self.d.asset_index)
        idx = {day:i for i,day in enumerate(self.dates)}
        marks = np.full((3,len(idx),len(self.d.assets)),np.nan)
        for code in ASSETS:
            if code in ('513100','513120'):
                assert not any(row[3]!=1 or row[4] for row in ext['assets'][code] if START<=row[0]<=END)
            raw = {x[0]:x[1:] for x in ext['assets'][code]}
            j = self.d.asset_index[code]
            for day,o,c,anchor in open_prices._marks(open_prices._rows(seed,ext,code)):
                if day in idx:
                    i = idx[day]
                    marks[:,i,j] = o,c,anchor
                    if day>=START:
                        # Different reinvestment prices on ex-dates.
                        opening,closing,split,cash = raw[day]
                        ratio = (closing*split+cash)/(opening*split+cash)
                        if not cash:
                            assert math.isclose(c/o,ratio,rel_tol=1e-8)
                        assert math.isclose(self.d.price(i,code)/anchor,ratio,rel_tol=1e-8)
        self.op,self.eod,self.anchor = [engine.Marks(a,self.d.asset_index) for a in marks]


def attribution(market, events, segments, metrics, steps, r):
    dates = [s.date for s in steps]
    assert dates == sorted([e['date'] for e in events if e['date']<=END]+[GAP])
    obs = {e['date']:e for e in events}
    d = market.d
    rows = []
    for i,s in enumerate(steps):
        c = s.holding
        t = s.i
        a = obs.get(s.date,{})
        dip = s.info['crash'] or s.info['protected']
        rows.append(dict(date=s.date,mark_nav=a.get('nav'),mark_target=a.get('to'),
                         close_target=c,close_nav=float(np.prod(1+r[:i+1])),
                         dip=dip,panic=s.info['panic'],bull=s.info['bull'],
                         mom20=d.value(t,c,'mom20'),score=d.score(t,c),
                         no_bear_entrant=not s.info['bull'] and not dip and not any(
                            d.value(t,k,'mom20')>.07 and not (s.info['panic'] and k==s.previous)
                            and not (d.value(t,k,'mom20')>.4 and d.value(t,k,'mom5')<=0)
                            for k in ('513100','513120','518880')),
                         **{k:d.price(t,k)/d.price(steps[0].i,k) for k in ('510300','511880','513100','513120','518880')}))
    table('daily.csv',rows)
    metrics['common'] = dict(end=END, marked=obs[END]['nav']-1,close=rows[-1]['close_nav']-1,
                             differences=[x['date'] for x in rows if x['mark_target'] and x['close_target']!=x['mark_target']],
                             benchmark={k:rows[-1][k]-1 for k in ('510300','511880','513100','513120','518880')})
    switches = []
    for seg in segments:
        a,b = seg['start'],seg['end']
        if b>END:
            continue
        i,j = steps[dates.index(a)].i,steps[dates.index(b)].i
        old,new = seg['code'],obs[b]['to']
        def gain(c,x,y):
            return d.price(y,c)/d.price(x,c)-1
        row = dict(start=a,end=b,old=old,new=new,dip=bool(seg['dip_channel']),
                   close_return=gain(old,i,j),mom20_entry=d.value(i,old,'mom20'),score_entry=d.score(i,old))
        for h in [1,3,5]:
            if j+h<=steps[-1].i:
                row['old_'+str(h)] = gain(old,j,j+h)
                row['new_'+str(h)] = gain(new,j,j+h)
                row['switch_edge_'+str(h)] = row['new_'+str(h)] - row['old_'+str(h)]
        switches.append(row)
    table('switches.csv', switches)
    save('forward.json', metrics)


def diagnostics(market, steps, r, prefix, post):
    days = [s for s in steps if s.date<=('2026-09-24' if prefix=='frozen' else END)]
    d = market.d
    heat = reselected = active = 0
    outcomes = []
    for idx,s in enumerate(days):
        prev = s.previous
        if d.informed(s.i,prev):
            heat += int(d.value(s.i,prev,'mom20')>.4 and d.value(s.i,prev,'mom5')<=0)
            if not s.info['protected'] and not s.info['crash'] and d.value(s.i,prev,'mom20')<=0:
                active += 1
                reselected += int(s.holding==prev)
        if s.info['protected'] and s.info['panic']:
            exit_step = next((x for x in days[idx+1:] if x.switched),None)
            if exit_step:
                outcomes.append(dict(date=s.date,code=prev,end=exit_step.date,
                                     remaining=d.price(exit_step.i,prev)/d.price(s.i,prev)-1))
    dips = [int(s.info['crash'] or s.info['protected']) for s in days]
    result = dict(days=len(days),dip_days=sum(dips),held_overheat=heat,
                  nonpositive_previous_mom20_no_dip=active,reselected=reselected,
                  locked_panic=outcomes)
    if prefix=='frozen':
        n=post['days']
        counts = np.convolve(dips,np.ones(n,dtype=int),mode='valid')
        dd = np.array([analysis.metrics(r[i+1:i+n])['mdd'] for i in range(len(counts))])
        result.update(windows=len(dd),window_marks=n,most_dip_days=int(max(counts)),
                      dd_at_least_post=int(sum(dd>=post['mdd'])),dd_quantiles=np.quantile(dd,[.5,.9,.95,.99]).tolist())
    save(prefix+'_diagnostics.json',result)


# Single changes plus one combined sizing diagnostic. Size overlays preserve instrument choice, including lock state.
def variants(market, clock, start):
    for name,kind,changes in [
        ('R2',0,{}),('cash_if_negative',0,dict(fallback_floor=0.)),
        ('cash_if_no_entrant',0,dict(fallback_mode='cash')),
        ('no_dip','no_dip',{}),('panic_exit','panic_exit',{}),
        ('half_dip','half',{}),('failure',1,{}),('failure_profit',2,{}),
        ('B4T0',4,{}),('V13','V13',{}),('lock3',0,dict(crash_lock=3)),
        ('deep_only',0,dict(crash_mask=1))]:
        base = market.cfg
        try:
            market.cfg = dict(base, **changes)
            steps = engine.decisions(market,clock,kind,start)
        finally:
            market.cfg = base
        yield name,steps,engine.replay(market,clock,steps)
        if name!='R2':
            continue
        for top in [1,4,6]:
            yield 'T'+str(top),steps,engine.replay(market,clock,steps,top)
        yield 'fixed75',steps,engine.replay(market,clock,steps,fixed=.75)
        for tag in ['half_negative','half_both_negative','half_volume_only','combined']:
            adjusted = []
            limit = False
            for s in steps:
                info = s.info
                if s.switched:
                    limit = info['crash'] and not (info['mom5']<=-.08 and
                        market.d.value(s.i-int(clock!='close'),s.holding,'ma250')<-.20)
                if tag=='half_volume_only' or (tag=='combined' and info['reason']!='trend'):
                    cut = limit and info['reason'] in ('dip_entry','dip_hold')
                else:
                    cut = info['reason']=='trend' and info['mom20']<=0 and (
                        tag=='half_negative' or info['score']<=0)
                adjusted.append(replace(s,weights=(.5,)) if cut else s)
            path = engine.replay(market,clock,adjusted)
            yield tag,adjusted,path
            if tag=='combined':
                # Ex post diagnostic only. Match average risk target over each entire run.
                risky = [x.holding not in (None,CASH) for x in steps]
                weight = float(np.mean(path['weight'][risky]))
                yield 'matched_combined',steps,engine.replay(market,clock,steps,fixed=weight)


def study():
    events,segments,metrics = audit()
    bundle,seed,ext = inputs()
    m = StudyMarket(bundle,seed,ext)
    summary = []
    post = None
    for start in (START, engine.START):
        for clock in engine.CLOCKS:
            for name,steps,path in variants(m,clock,start):
                dates = [s.date for s in steps]
                if name=='R2' and clock=='close':
                    ref = run_reference(*bundle,start=start)
                    np.testing.assert_allclose(engine.net(path,1),ref['returns'],rtol=0,atol=1e-12)
                    assert [s.holding for s in steps]==[t['holding'] for t in ref['trace']]
                    if start==START:
                        post = analysis.metrics(ref['returns'])
                    diagnostics(m,steps,engine.net(path,1),'post' if start==START else 'frozen',post)
                    if start==START:
                        attribution(m,events,segments,metrics,steps,engine.net(path,1))
                for bp in (1,11):
                    r = engine.net(path,bp)
                    check = dict(R2='B0T0',B4T0='B4T0',failure='B1T0',failure_profit='B2T0',T1='B0T1',T4='B0T4',T6='B0T6')
                    if name in check:
                        with np.load(analysis.OUT/'paths.npz') as old:
                            prefix = 'full' if start==engine.START else 'release'
                            prev = old[f'{prefix}_{clock}_{bp}'][list(old['names']).index(check[name])]
                            np.testing.assert_allclose(r[:len(prev)],prev,atol=1e-12,rtol=0)
                    periods = {'post':slice(None),'since_dec17':slice(dates.index('2026-12-17'),None)} if start==START else {
                        'full':slice(None),'frozen':slice(0,dates.index('2026-09-24')+1),
                        'dev':analysis.span(dates,2014,2023),'2024-25':analysis.span(dates,2024,2025),
                        '2026':analysis.span(dates,2026,2026)}
                    for period,sl in periods.items():
                        summary.append(dict(model=name,clock=clock,bp=bp,period=period,
                            start=dates[sl][0],end=dates[sl][-1],**analysis.metrics(r[sl]),
                            exposure=float(np.mean(path['weight'][sl])),
                            switches=sum(s.switched and s.previous is not None for s in steps[sl]),
                            orders=int(path['filled'][sl].sum()),blocks=int(path['blocked'][sl].sum())))
    table('comparison.csv',summary)


if __name__=='__main__':
    study()
