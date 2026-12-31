"""Adaptive research overlays. Indicators use only the asset's own observed quotes."""
from dataclasses import dataclass, replace
from math import log, log1p, sqrt, hypot, isfinite
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from v12.reference import CASH
from v12_live.constants import ASSETS
from v13.policy import Rotation
from v13.study import R2


@dataclass(frozen=True)
class Rule:
    entry: bool = False
    size: bool = False
    protect: bool = False
    top: bool = False
    weak: bool = False
    panic: str = "legacy"
    slow: int = 500
    scale: float = 1.


JOINT = Rule(True, True, True, True, True, panic="own")
RULES = dict(entry=Rule(entry=True), size=Rule(size=True), protect=Rule(protect=True),
             top=Rule(top=True, panic="own"), weak=Rule(weak=True),
             bottom=Rule(True, True, True), exit=Rule(top=True, weak=True, panic="own"),
             joint=JOINT, joint250=replace(JOINT, slow=250),
             joint400=replace(JOINT, slow=400), joint600=replace(JOINT, slow=600),
             easier=replace(JOINT, scale=.8), harder=replace(JOINT, scale=1.2))


FIRST_STAGE = tuple(RULES)
RULES.update(trail=Rule(top=True), unclipped=Rule(panic="own"),
             size_weak=Rule(size=True, weak=True),
             overlay=Rule(size=True, weak=True, top=True),
             size250=Rule(size=True,slow=250),size400=Rule(size=True,slow=400),
             size600=Rule(size=True,slow=600), pool_panic=Rule(panic="pool"),
             pool_entry=Rule(entry=True,panic="floor5"), pooled=replace(JOINT,panic="pool"))


def roll(x, window, op, lag=0):
    out = np.full(len(x), np.nan)
    if len(x) >= window+lag:
        out[window-1+lag:] = op(sliding_window_view(x[:len(x)-lag], window), axis=1)
    return out


def own(price, volume):
    """A bar t's shock scale ends at t-5. Today's volume never enters its reference."""
    x = np.asarray(price, float)
    v = np.asarray(volume, float)
    r = np.diff(np.log(x), prepend=np.nan)
    prior = roll(r, 250, np.std, 5)
    sig = np.maximum(roll(r, 20, np.std, 5), roll(r, 60, np.std, 5))
    avg = roll(v, 20, np.mean, 1)
    ratio = np.divide(v, avg, out=np.full(len(x), np.nan), where=avg>0)
    q1,q3 = [roll(ratio, 250, lambda w,axis: np.quantile(w,p,axis=axis), 1)
             for p in (.25,.75)]
    gap = np.full(len(x), np.nan)
    gap[5:] = np.log(x[:-5]/x[5:])
    ans = dict(annual_daily=prior,shock=np.divide(gap, sqrt(5)*sig, out=np.full(len(x),np.nan), where=sig>0),
               vol_fence=q3+1.5*(q3-q1), risk5=sqrt(5)*sig)
    for n in (250,400,500,600):
        bias = x/roll(x,n,np.mean)-1
        unit = prior*sqrt((n-1)*(2*n-1)/(6*n))
        ans[f'z{n}'] = np.divide(np.log1p(bias),unit,out=np.full(len(x),np.nan),where=unit>0)
    return ans


def enrich(market, seed, ext):
    d = market.d
    index = {day:i for i,day in enumerate(market.dates)}
    extra = {}
    for c in ASSETS:
        j = d.asset_index[c]
        prefix = [(r[0],r[2],r[3]) for r in seed['tr'][c]]
        # Only observed dates, never a forward-filled bar. Use split-normalized volumes.
        tail = ext[c]
        rows = prefix + tail
        ix = [(i,index[r[0]]) for i,r in enumerate(rows) if r[0] in index]
        k,t = map(np.array,zip(*ix))
        x,v = np.array([r[1:] for r in rows]).T
        np.testing.assert_array_equal(x[k],d.features[t,j,d.fields['close']])
        for key,y in own(x,v).items():
            if key not in extra:
                extra[key] = np.full(d.features.shape[:2],np.nan)
            extra[key][t,j] = y[k]
    valid = d.features[:,:,d.fields['valid']]>0
    for key,values in [('pool_day',d.features[:,:,d.fields['vol20']]),('pool5',extra['risk5']),('pool_year',extra['annual_daily'])]:
        pool = np.where(valid,values,np.nan)
        med = [np.median(x[np.isfinite(x)]) if np.isfinite(x).any() else np.nan for x in pool]
        extra[key] = np.broadcast_to(np.array(med)[:,None],values.shape)
    d.fields = dict(d.fields,**{name:d.features.shape[2]+i for i,name in enumerate(extra)})
    d.features = np.concatenate([d.features,np.stack(list(extra.values()),axis=2)],axis=2)


def context(d,s,c,rule):
    def get(field):
        return d.value(s,c,field)
    a,b = get('z250'), get(f'z{rule.slow}')
    slow = b if isfinite(b) else a
    vol = get('volume_ratio') > get('vol_fence')
    shock = get('shock')
    if rule.panic in ('pool','floor5') and get('pool5')>get('risk5'):
        shock *= get('risk5')/get('pool5')
    hit = a < -rule.scale and slow < 0 and shock >= rule.scale*(1 if vol else 2)
    return dict(z250=a, slow=slow, long_z=(a+slow)/2, shock=shock, exceptional=vol,
                hit=hit, has_slow=isfinite(b))


def initial(z):
    # Depth against the long trend. Old-entry ablation can have positive long_z.
    return abs(min(z,0.))/hypot(1,z) if z<0 else 0.


def dip_weight(start, rebound, gain, loss, decline):
    raised = start+(1-start)*min(1.,max(0.,rebound))
    cap = 1/max(1.,gain,loss if decline else 0.)
    return min(raised,cap)


def top_weight(heat, drawdown, weak):
    if not weak:
        return 1.
    return 1/(1+max(0.,heat-1)*max(0.,drawdown-1))


class Model(Rotation):
    def __init__(self,d,cfg,kind,scale=1.):
        self.kind = kind
        self.rule = RULES[kind]
        if self.rule.top:
            cfg = dict(cfg,overheat=float('inf'))
        super().__init__(d,cfg,R2)
        self.heat = 0.

    def emergency(self,s,account):
        if self.rule.panic in ('legacy','floor5'):
            return super().emergency(s,account)
        d,c = self.data,account.holding
        if not d.informed(s,c):
            return False
        account.asset_peak = max(account.asset_peak,d.price(s,c))
        sigma = d.value(s,c,'vol20')
        if self.rule.panic=='pool':
            sigma = max(sigma,d.value(s,c,'pool_day'))
        return sigma>0 and d.value(s,c,'ret1') <= -self.config['panic']*sigma

    def crash_candidate(self,s,i,state,can_sell,ranked):
        if not self.rule.entry:
            return super().crash_candidate(s,i,state,can_sell,ranked)
        if can_sell:
            for c in ranked:
                if c!=state.holding and c in self.trade_pool and context(self.data,s,c,self.rule)['hit']:
                    self.new_strength = 1.
                    return c
        return None

    def filled(self,state,code,price,info,i):
        super().filled(state,code,price,info,i)
        self.heat = max(0.,info.get('long_z',0.))
        self.low = price
        self.bounce = 0.
        self.initial = info.get('initial',1.)
        self.sigma0 = info.get('sigma')

    def decision(self,i,state):
        c,w,info = self.decide(i,state)
        if c in (CASH,None) or w is None:
            return c,(w,),info
        d,s = self.data,i-self.config['lag']
        p = d.price(s,c)
        ctx = context(d,s,c,self.rule)
        info.update(ctx)
        same = c==state.holding
        if same:
            self.heat = max(self.heat,ctx['long_z'])
        if info['crash']:
            if self.rule.size:
                # Old-trigger control may be above MA500. Use MA250 in that case.
                z = ctx['long_z'] if ctx['slow']<0 else ctx['z250']
                w = initial(z) if isfinite(z) and z<0 else 1.
            info['initial'] = w
        elif info['protected'] and (self.rule.size or self.rule.protect):
            self.low = min(self.low,p)
            self.bounce = max(self.bounce,log(p/self.low)/self.sigma0)
            gain = log1p(info['peak_gain'])/(sqrt(5)*self.sigma0) if self.rule.protect else 0.
            loss = -log(p/self.entry)/self.sigma0
            down = (self.rule.protect and state.age-self.config['lag']>=3 and
                    all(d.value(s-j,c,'ret1')<0 for j in range(3)))
            w = dip_weight(self.initial,self.bounce,gain,loss,down)
            if down and loss>1:
                info['reason'] = 'persistent_loss'
            elif gain>1:
                info['reason'] = 'rebound_cap'
        elif not info['protected']:
            if same and self.rule.top and info['peak_gain']>0:
                draw = -log1p(-info['drawdown'])/info['sigma']
                weak = info['mom5']<0 and d.value(s,c,'ma5')<0
                w = top_weight(self.heat,draw,weak)
                if w<1:
                    info['reason'] = 'heat_reversal'
            if self.rule.weak and info['mom20']<=0 and info['score']<=0:
                deficit = -log1p(info['mom20'])/(sqrt(20)*info['sigma'])
                cap = 1/(1+deficit)
                if cap<w:
                    w = cap
                    info['reason'] = 'weak_trend'
        if not 0<w<=1:
            raise ValueError('Invalid risk weight')
        return c,(w,),info
