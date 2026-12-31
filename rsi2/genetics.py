"""Restricted genetic programming. All input to the evaluator is operator data.

External material can suggest a feature from our vocabulary. Nothing from an
abstract, a prompt, or a model response is parsed as Python or as an order.
"""
import math
import random
import re
from .formula import canonical,identity,program,explain,TERMS
from .evaluate import BUDGET

THEMES={
 'trend':('趋势转向','weak5 retrace disagree loss','weak20 weak60 heat trend below20',
          '快慢动量发生分歧时，降低对近期趋势的依赖。'),
 'reversal':('反弹确认','shallow loss shock retrace','thin surge weak5 weak20 heat',
             '长期位置较浅或下跌仍未企稳时，检验减小抄底暴露的代价。'),
 'volatility':('波动防御','stress surge shock','weak5 loss below20 heat fragile',
               '比较高波动与下行信号共同出现时的损失和错过的反弹。'),
 'breadth':('广度轮动','narrow fragile isolation','below20 weak5 weak60 trend heat',
            '在境内 ETF 池强势品种稀少时，检验个体强弱是否仍可信。'),
 'liquidity':('量价背离','volume thin','loss shock bounce weak5 heat disagree',
              '仅以量比作成交活跃度代理，检验价格和成交量分歧。')}
# Operators are selectable; their arithmetic and the gate are not.
COMBINE=('min','mul','mean','diff','rms','max')
MODES=('发明','变异','交叉')


def weights(values):
    """A shrunk softmax, maintaining positive exploration for every arm."""
    raw={}
    for k,feedback in values.items():
        # Only new outcomes add weight. Overlapping historical scores are not
        # treated as independent observations; keep only the last history score.
        total=sum(max(-1.,min(1.,v)) for v in feedback)
        raw[k]=math.exp(2*total/(2+len(feedback)))
    return {k:v/sum(raw.values()) for k,v in raw.items()}


def learn(records):
    """Estimate family and proposal-method allocation from previous trials."""
    by_family={k:[] for k in THEMES}
    by_mode={k:[] for k in MODES}
    historical={}
    for item in records:
        if item.get('feedback') is not None:
            for key,group in [('family',by_family),('mode',by_mode)]:
                group[item[key]].append(item['feedback'])
        # Keep one latest, bounded development-only signal per arm.
        for key in ('family','mode'):
            historical[key,item[key]]=math.tanh(8*item['score'])
    for (key,name),value in historical.items():
        (by_family if key=='family' else by_mode)[name].append(value)
    return weights(by_family),weights(by_mode)


def draw(rng,dist):
    return rng.choices(list(dist),list(dist.values()))[0]


def fragment(rng,node):
    if type(node) is str or rng.random()<.35:
        return node
    return fragment(rng,rng.choice(node[1:]))


def rewrite(rng,tree,new):
    if type(tree) is str:
        return new
    j=rng.choice((1,2))
    out=list(tree)
    out[j]=rewrite(rng,tree[j],new)
    return out


def possible(expr):
    # Necessary condition for nonzero output: exclusive price and volume
    # directions cannot be required simultaneously by min/product branches.
    def test(node,positive,loud):
        if type(node) is str:
            if node in ('weak5','shock'):
                return not positive
            if node=='bounce':
                return positive
            if node in ('volume','thin'):
                return (node=='volume')==loud
            return True
        left,right=[test(t,positive,loud) for t in node[1:]]
        if node[0]=='diff':
            return left
        return left and right if node[0] in ('min','mul') else left or right
    return any(test(expr,a,b) for a in (False,True) for b in (False,True))


def propose(records,themes,seed,born,generation):
    rng=random.Random(seed)
    used={v['id'] for v in records}
    family_weights,mode_weights=learn(records)
    result=[]
    for index in range(BUDGET):
        family=list(THEMES)[index] if index<len(THEMES) else draw(rng,family_weights)
        name,terms,joins,idea=THEMES[family]
        clues=themes.get(family,{})
        tags=list(dict.fromkeys(x for x in clues.get('terms',[]) if type(x) is str and x in TERMS))
        ids=[x for x in clues.get('paper_ids',[]) if type(x) is str and re.fullmatch('p[0-9a-f]{12}',x)][:4]
        previous=sorted([x for x in records if x['family']==family and x.get('status')!='暂停'],
                        key=lambda x:x['score'],reverse=True)[:3]
        for attempt in range(96):
            parents=[]
            mode='发明' if index<len(THEMES) or not previous else draw(rng,mode_weights)
            # Guarantee structural search after the seed generation.
            if previous and index==len(THEMES):
                mode='变异'
            if previous and index==len(THEMES)+1:
                mode='交叉'
            a=rng.choice(terms.split())
            b=rng.choice(joins.split())
            # Avoid collapsing a three-signal thesis into x - x or x * x.
            terms_from_paper=[x for x in tags if x not in (a,b)]
            source=rng.choice(terms_from_paper or [x for x in terms.split() if x!=a])
            branch=[rng.choice(COMBINE),a,b]
            scope={'reversal':'dip','liquidity':'rank' if index==4 else 'trend',
                   'volatility':'all'}.get(family,'trend')
            curve=rng.choice(('sqrt','linear'))
            if mode=='发明':
                expr=[rng.choice(('min','mul','mean','diff')),branch,source]
                if index>=5:
                    scope=rng.choice(('trend','rank','all','dip'))
            else:
                parent=rng.choice(previous)
                parents=[parent['id']]
                scope=parent['spec']['scope']
                tree=parent['spec']['expr']
                if mode=='交叉':
                    peers=[r for r in records if r['family']!=family and r['status']!='暂停']
                    if not peers:
                        continue
                    other=rng.choice(peers)
                    parents.append(other['id'])
                    piece=fragment(rng,other['spec']['expr'])
                else:
                    piece=[rng.choice(COMBINE),source,b]
                expr=rewrite(rng,tree,piece)
            try:
                spec=canonical(dict(expr=expr,scope=scope,curve=curve))
            except ValueError:
                continue
            key=identity(spec)
            if key in used or not possible(expr) or not (set(program(spec['expr'])) & set(terms.split())):
                continue
            used.add(key)
            result.append(dict(id=key,name=f'G{generation:02d} · {name} {index+1:02d}',
                  born=born,family=family,mode=mode,parents=parents,spec=spec,
                  formula=explain(spec),hypothesis=idea,paper_ids=ids))
            break
        else:
            raise RuntimeError('cannot generate distinct bounded program')
    return result,family_weights,mode_weights
