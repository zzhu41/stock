"""Restricted factor programs compiled to typed, bounded postfix instructions.

Only signals at one observed quote are addressable. No eval, imports, arbitrary
paths, future bars, generated Python callbacks or proposed risk thresholds.
"""
from hashlib import sha256
import json
from math import hypot, isfinite, log, sqrt
from operator import mul
from . import ROOT
from v14.policy import Strategy
from v12_live.constants import CASH


def engine_id():
    from v14.ledger import release
    files = ('rsi2/formula.py','v10_deep/reference.py','v12/reference.py',
             'v13/engine.py','v10_live/policy.py','v12_live/policy.py')
    h = sha256(release().encode())
    for path in files:
        h.update((ROOT/path).read_bytes())
    return h.hexdigest()


TERMS = {'weak5':'五日走弱','weak20':'月动量弱','weak60':'季动量弱','slow':'长线转弱',
         'retrace':'跌破五日线','below20':'跌破月线','trend':'趋势评分弱',
         'shock':'五日冲击','loss':'单日下行','heat':'长期过热','shallow':'长期未超跌',
         'volume':'异常放量','thin':'缩量','surge':'当日异动','stress':'高波动',
         'narrow':'上涨广度不足','fragile':'双弱占优','isolation':'无外部强势',
         'disagree':'快慢分歧','bounce':'反弹过快','gap':'短长均线负偏离'}
OPS = {'min':min,'max':max,'mean':lambda a,b:(a+b)/2,'mul':mul,
       'diff':lambda a,b:max(0.,a-b),'rms':lambda a,b:hypot(a,b)/sqrt(2)}
SCOPES={'trend':'普通仓降险','dip':'抄底定仓','all':'全程降险','rank':'普通候选重排'}
CURVES={'sqrt':'平方根','linear':'线性'}
LABEL={'min':'较小值','max':'较大值','mean':'均值','mul':'乘积','diff':'正差','rms':'均方根'}


def dump(v):
    return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)


def canonical(spec):
    if type(spec) is not dict or set(spec)!={'scope','curve','expr'}:
        raise ValueError('strategy schema')
    def node(x,level=0):
        if level>4:
            raise ValueError('tree depth')
        if type(x) is str and x in TERMS:
            return x
        if type(x) is not list or len(x)!=3 or type(x[0]) is not str or x[0] not in OPS:
            raise ValueError('instruction')
        a,b=node(x[1],level+1),node(x[2],level+1)
        if a==b:
            raise ValueError('redundant operands')
        if x[0]!='diff' and dump(b)<dump(a):
            a,b=b,a
        return [x[0],a,b]
    if (type(spec['scope']) is not str or spec['scope'] not in SCOPES or
            type(spec['curve']) is not str or spec['curve'] not in CURVES):
        raise ValueError('policy')
    tree=node(spec['expr'])
    if isinstance(tree,str) or len(program(tree))>15:
        raise ValueError('tree size')
    return dict(scope=spec['scope'],curve=spec['curve'],expr=tree)


def program(tree):
    if type(tree) is str:
        return [tree]
    return program(tree[1])+program(tree[2])+[tree[0]]


def identity(spec):
    return 's2_'+sha256(dump(canonical(spec)).encode()).hexdigest()[:16]


def explain(spec):
    def label(tree):
        if type(tree) is str:
            return TERMS[tree]
        return LABEL[tree[0]]+'('+label(tree[1])+', '+label(tree[2])+')'
    s=canonical(spec)
    return SCOPES[s['scope']]+' · '+CURVES[s['curve']]+' · '+label(s['expr'])


def term(key,d,i,c):
    def get(k):
        return d.value(i,c,k)
    sigma=max(1.e-8,get('vol20'))
    if key in ('weak5','weak20','weak60'):
        n=int(key[4:])
        x=-get('mom'+str(n))/(sqrt(n)*sigma)
    elif key=='slow':
        x=-get('ma180')/(sqrt(60)*sigma)
    elif key=='retrace':
        x=-get('ma5')/sigma
    elif key=='below20':
        x=-get('ma20')/(sqrt(5)*sigma)
    elif key=='trend':
        x=-d.score(i,c)/sqrt(250)
    elif key=='shock':
        x=get('shock')-1
    elif key=='loss':
        x=-get('ret1')/sigma
    elif key in ('heat','shallow'):
        z=get('z500')
        if not isfinite(z):
            z=get('z250')
        x=z-1 if key=='heat' else 1+z
    elif key in ('volume','thin'):
        x=log(max(get('volume_ratio'),1e-8))*(1 if key=='volume' else -1)
    elif key=='surge':
        x=abs(get('ret1'))/sigma-1
    elif key=='stress':
        x=sigma/max(1.e-8,get('annual_daily'))-1
    elif key in ('narrow','fragile','isolation'):
        b=d.days[i]
        if not b['valid']:
            return 0.
        n=b['domestic']
        x={'narrow':1-2*b['rising']/n,'fragile':2*b['weak']/n-1,
           'isolation':float(not b['leaders'])}[key]
    elif key=='disagree':
        x=(get('mom20')/2-get('mom5'))/(sqrt(5)*sigma)
    elif key=='bounce':
        x=get('mom5')/(sqrt(5)*sigma)-1
    elif key=='gap':
        x=(get('ma250')-get('ma20'))/(sqrt(60)*sigma)
    else:
        raise ValueError('unrecognized term')
    return max(0.,min(x,3.)) if isfinite(x) else 0.


def evaluate(code,d,i,c):
    stack=[]
    for op in code:
        if op in OPS:
            b=stack.pop()
            a=stack.pop()
            stack.append(min(3.,OPS[op](a,b)))
        else:
            stack.append(term(op,d,i,c))
    if len(stack)!=1 or not 0<=stack[0]<=3:
        raise ValueError('invalid program result')
    return stack[0]


def factory(spec,blocked=False):
    s=canonical(spec)
    code=tuple(program(s['expr']))
    def pressure(d,i,c):
        x=evaluate(code,d,i,c)
        return sqrt(1+x)-1 if s['curve']=='sqrt' else x

    class Generated(Strategy):
        def __init__(self,d,cfg,kind,scale=1.):
            super().__init__(d,cfg,'v14',scale)

        def choose_regular(self,day,execution_day,account,bull,panic,ranked):
            if s['scope']=='rank':
                # Distinct score lane only for ordinary candidates, never a
                # replacement for the raw momentum/eligibility or dip logic.
                ordered=[(j+pressure(self.data,day,c)*sqrt(len(ranked)),j,c)
                         for j,c in enumerate(ranked) if c in self.trade_pool]
                ranked=[c for _,_,c in sorted(ordered)]
            return super().choose_regular(day,execution_day,account,bull,panic,ranked)

        def decision(self,i,state):
            c,weights,info=super().decision(i,state)
            if blocked and c in ('513100','513120') and c!=state.holding:
                return self.single(i,state,'valuation')
            if c in (None,CASH) or weights[0] is None:
                return c,weights,info
            dip=info['protected'] or info['crash']
            if s['scope'] in ('all','dip' if dip else 'trend'):
                p=pressure(self.data,i-self.config['lag'],c)
                info['factor']=p
                if p>0:
                    weights=(weights[0]/(1+p),)
                    info['reason']='factor'
            return c,weights,info
    return Generated
