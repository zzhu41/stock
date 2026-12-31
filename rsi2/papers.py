"""Public metadata -> bounded, local research hints. No model tools or code execution."""
import argparse
from datetime import datetime, date, timedelta
from hashlib import sha256
import html
import json
from pathlib import Path
import re
import time
import unicodedata
import xml.etree.ElementTree as ET

import requests
import signal_store as store
from . import OUT

SCHEMA = 1
MAX_BYTES = 2 * 1024 * 1024
PER_FAMILY = 4  # plus one immutable seed per family
CROSSREF = 'https://api.crossref.org/works'
ARXIV = 'https://export.arxiv.org/api/query'
DOI = re.compile(r'10\.[0-9]{4,9}/[a-z0-9][a-z0-9._()/+-]{1,145}', re.I)
AX = re.compile(r'https?://arxiv\.org/abs/(\d{4}\.\d{4,5})(?:v\d+)?')
FAMILIES = {
    'trend': ('time series momentum stock returns',
              '比较短期转弱和中期趋势分歧时的持仓风险，检验是否过早退出强趋势。',
              ['mom5','mom20','mom60','ma20','ma180','score'],
              ['weak5','weak20','weak60','slow','trend','disagree']),
    'reversal': ('short term reversal stock returns',
                 '区分长期偏离与短期冲击，比较反弹确认前后试仓和减仓的机会成本。',
                 ['mom5','ma5','ma250','ma500','ret1'],
                 ['shock','bounce','shallow','gap','heat','retrace']),
    'volatility': ('volatility managed portfolios risk timing',
                   '检验波动跳升期的降仓是否优于同平均暴露对照，并计入恢复时错失的收益。',
                   ['vol20','prior_vol20','prior_vol60','ret1'],
                   ['surge','stress','loss']),
    'breadth': ('"advance-decline" stock',
                '比较广度收缩与外部强势品种消失的共同作用，单列过早清仓错过的反弹。',
                ['breadth20','mom20','ma20','ma180'],
                ['narrow','fragile','isolation']),
    'liquidity': ('liquidity turnover stock return reversals',
                  '分别检验放量冲击和缩量回落，量比只作代理，按费率重新核算。',
                  ['volume_ratio','ret1','mom5','vol20'],
                  ['volume','thin','shock','stress']),
}
# These are manually checked evidence summaries, not machine-generated conclusions.
SEEDS = {
    'trend': ('10.1016/j.jfineco.2023.05.007', 2023, 'Momentum turning points',
              '研究快慢趋势方向的分歧，讨论转折期的反应速度与噪声。'),
    'reversal': ('10.1080/0015198X.2025.2533099', 2025,
                 'Short-Term Moving Average Distance and the Cross-Section of Stock Returns',
                 '研究月末个股相对十日均线的距离与后续横截面收益，未检验本系统的日频长均线。'),
    'volatility': ('10.3386/w22208', 2016, 'Volatility Managed Portfolios',
                   '在多个因子组合中检验波动升高时降低风险敞口的影响。'),
    'breadth': ('10.1016/j.econmod.2020.04.006', 2021,
                'Herding for profits: Market breadth and the cross-section of global equity returns',
                '研究不同国家与行业组合中上涨、下跌家数差与后续收益的关系。'),
    'liquidity': ('10.1080/0015198X.2023.2292534', 2024, 'Reversals and the Returns to Liquidity Provision',
                  '研究不同波动和换手水平下个股短期反转的强度与速度。'),
}
PATTERNS = {
    'breadth': r'\b(market breadth|breadth indicators?|advance[- ]decline|stock market diffusion)\b',
    'trend': r'\b(momentum|trend[- ]following|time[- ]series trend|moving average)\b',
    'reversal': r'\b(reversals?|reversing|mean[- ]revert\w*|mean[- ]reversion|contrarian|overreaction)\b',
    'liquidity': r'\b(liquidity|illiquidity|turnover|trading volume|bid[- ]ask)\b',
    'volatility': r'\b(volatility|variance targeting|volatility[- ]managed)\b',
}
TOPICS = {
    'disagree': ('趋势转折', r'turning points?|regime|trend reversal|fast and slow'),
    'weak5': ('短期动量', r'short[- ](?:term|run)|weekly'),
    'weak20': ('月度动量', r'monthly|one[- ]month'),
    'slow': ('长线趋势', r'long[- ](?:term|run)|long horizon'),
    'trend': ('动量', r'momentum|trend[- ]following'),
    'shock': ('冲击', r'shocks?|crash|jump|extreme'),
    'gap': ('均线偏离', r'moving average|deviation'),
    'bounce': ('反转', r'reversal|rebound|contrarian|mean[- ]rever'),
    'loss': ('下行', r'downside|drawdown|losses'),
    'surge': ('波动变化', r'volatility (?:timing|shock|dynamics|regime)|time[- ]varying'),
    'stress': ('风险波动', r'volatility|variance'),
    'narrow': ('广度', PATTERNS['breadth']),
    'volume': ('成交活跃度', r'turnover|trading volume|liquidity provision'),
    'thin': ('流动性约束', r'illiquid|bid[- ]ask|transaction cost'),
}
UNRELATED = re.compile(r'crypto|bitcoin|blockchain|automated market mak|art auctions?|decentralized|tokenized',re.I)
MARKET = re.compile(r'\b(stocks?|equity|equities|etfs?|portfolios?|trading|asset pric\w*|futures|securities)\b', re.I)


def clean(s):
    if not isinstance(s,str):
        return ''
    s = unicodedata.normalize('NFKC',html.unescape(s[:25000]))
    s = re.sub(r'<[^>]*>', ' ',s)
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in s).split())


def identifier(url):
    return 'p'+sha256(url.casefold().encode('utf-8')).hexdigest()[:12]


def hints(family,context):
    keys = [k for k,(_,pattern) in TOPICS.items() if re.search(pattern,context,re.I)]
    permitted = FAMILIES[family][3]
    terms = [k for k in keys if k in permitted]
    for k in permitted:
        if len(terms)>=2:
            break
        if k not in terms:
            terms.append(k)
    return terms,[TOPICS[k][0] for k in keys[:5]]


def seeds():
    result=[]
    for fam,(doi,year,title,summary) in SEEDS.items():
        url = 'https://doi.org/'+doi
        _,hypothesis,tags,terms = FAMILIES[fam]
        result.append(dict(id=identifier(url),family=fam,title=title,year=year,url=url,
                           source='文献种子',abstract_available=False,summary=summary,
                           hypothesis=hypothesis,tags=tags,terms=terms,topics=[],observed_at=None))
    return result


def classify(title,abstract,year,url,source,day):
    title,abstract = clean(title),clean(abstract)
    if (len(abstract)<90 or not 10<=len(title)<=220 or type(year) is not int or
            not 1990<=year<=day.year or re.search(r'(?:[<>]|https?://|www\.|javascript:|^retract|^withdraw)',title,re.I)):
        return None
    if UNRELATED.search(title) or not MARKET.search(title+' '+abstract):
        return None
    matches=[k for k,p in PATTERNS.items() if re.search(p,title,re.I)]
    if not matches:
        return None
    # The title must match a research family, and the abstract must independently confirm it.
    fam=next((k for k in matches if re.search(PATTERNS[k],abstract,re.I)),None)
    if not fam:
        return None
    terms,topics=hints(fam,abstract)
    if not topics:
        return None
    _,hypothesis,tags,_=FAMILIES[fam]
    return dict(id=identifier(url),family=fam,title=title,year=year,url=url,source=source,
                abstract_available=True,abstract_sha256=sha256(abstract.encode()).hexdigest(),
                topics=topics,summary='摘要命中'+ '、'.join(topics)+'。方向与有效性待验证。',
                hypothesis=hypothesis,tags=tags,terms=terms,observed_at=day.isoformat())


def crossref(payload,day):
    items=json.loads(payload)['message']['items']
    if not isinstance(items,list):
        raise ValueError('metadata shape')
    result=[]
    for row in items[:30]:
        try:
            doi=row['DOI']
            parts=row['published']['date-parts'][0]
            when=date(*((list(parts)+[1,1])[:3]))
            if when>day or not DOI.fullmatch(doi):
                continue
            paper=classify(row['title'][0],row['abstract'],parts[0],
                           'https://doi.org/'+doi,'Crossref',day)
            if paper:
                result.append(paper)
        except (KeyError,IndexError,TypeError,ValueError,OverflowError):
            continue
    return result


def arxiv(payload,day):
    if re.search(rb'<!ENTITY|<!DOCTYPE',payload,re.I):
        raise ValueError('non-Atom markup')
    atom='{http://www.w3.org/2005/Atom}'
    root=ET.fromstring(payload)
    if root.tag!=atom+'feed':
        raise ValueError('metadata shape')
    result=[]
    for item in root.findall(atom+'entry')[:50]:
        key=AX.fullmatch(item.findtext(atom+'id',''))
        try:
            published=date.fromisoformat(item.findtext(atom+'published','')[:10])
            updated=date.fromisoformat(item.findtext(atom+'updated','')[:10])
            if not key or max(published,updated)>day:
                continue
            paper=classify(item.findtext(atom+'title',''),item.findtext(atom+'summary',''),
                          published.year,'https://arxiv.org/abs/'+key[1],'arXiv',day)
            if paper:
                result.append(paper)
        except ValueError:
            continue
    return result


def queries(day):
    titles=' OR '.join('ti:"'+s+'"' for s in ('momentum','reversal','market breadth','volatility','liquidity'))
    yield 'arXiv',ARXIV,dict(search_query='(cat:q-fin.PM OR cat:q-fin.TR OR cat:q-fin.ST) AND ('+titles+')',
                            sortBy='submittedDate',sortOrder='descending',max_results=40)
    for name,(query,*_) in FAMILIES.items():
        yield name,CROSSREF,{'query.title':query,'filter':'has-abstract:true,until-pub-date:'+day.isoformat(),
                             'rows':30 if name=='breadth' else 20,'select':'title,DOI,abstract,published'}


def request(url,params):
    if url not in (ARXIV,CROSSREF):
        raise ValueError('unknown source')
    with requests.Session() as session:
        session.trust_env=False  # No automatic credentials, netrc or session state.
        with session.get(url,params=params,headers={'User-Agent':'ETFResearchMetadata/1.0'},
                         timeout=(4,9),stream=True,allow_redirects=False) as r:
            if r.status_code!=200:
                r.raise_for_status()
                raise ValueError('non-success HTTP status')
            data=bytearray()
            for chunk in r.iter_content(65536):
                if len(data)+len(chunk)>MAX_BYTES:
                    raise ValueError('response size')
                data.extend(chunk)
            return bytes(data)


def title_key(p):
    return re.sub(r'[\W_]+','',p['title'].casefold())


def combine(candidates):
    chosen=seeds()
    ids={p['id'] for p in chosen}
    titles={title_key(p) for p in chosen}
    counts=dict.fromkeys(FAMILIES,0)
    for p in sorted(candidates,key=lambda r:(
            bool(re.search(r'\b(stocks?|equity|equities|portfolios?|ETFs?)\b',r['title'],re.I)),
            r['year'],r['observed_at']),reverse=True):
        if UNRELATED.search(p['title']):
            continue
        if p['id'] in ids or title_key(p) in titles or counts[p['family']]>=PER_FAMILY:
            continue
        chosen.append(p)
        ids.add(p['id'])
        titles.add(title_key(p))
        counts[p['family']]+=1
    return chosen


def themes(rows):
    groups={}
    for fam,(_,hypothesis,tags,terms) in FAMILIES.items():
        matches=[p for p in rows if p['family']==fam]
        signal=[k for p in matches if p['abstract_available'] for k in p['terms']]
        ranked=sorted(terms,key=lambda k:-signal.count(k))
        groups[fam]=dict(hypothesis=hypothesis,tags=tags,terms=ranked,
                         paper_ids=[p['id'] for p in matches],online=len(matches)-1)
    return groups


def cached(path,now):
    try:
        old=store.read_json(path)
        if (not isinstance(old,dict) or old['schema']!=SCHEMA or
                old['checksum']!=store.record_digest(old)):
            return None
        at=datetime.fromisoformat(old['generated_at'])
        if at>now or len(old['papers'])>len(FAMILIES)*(PER_FAMILY+1):
            return None
        return old
    except (TypeError,ValueError,KeyError,OSError):
        return None


def run(path=OUT/'papers.json',*,offline=False,refresh=False,fetch=request,sleep=time.sleep,now=None):
    path=Path(path)
    now=now or datetime.now(store.TZ)
    path.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    with store.file_lock(path.parent/'papers.lock'):
        old=cached(path,now)
        if old and (offline or (not refresh and old['status']!='offline' and
                 now-datetime.fromisoformat(old['generated_at'])<timedelta(hours=24))):
            return old
        rows=[]; issues=[]; hits={}; blocked=set()
        if not offline:
            for key,url,params in queries(now.date()):
                if url in blocked:
                    continue
                try:
                    if url==CROSSREF and any(k!='arXiv' for k in hits):
                        sleep(1.1)
                    payload=fetch(url,params)
                    found=(arxiv if url==ARXIV else crossref)(payload,now.date())
                    rows.extend(found)
                    hits[key]=len(found)
                except (requests.RequestException,ValueError,TypeError,KeyError,ET.ParseError,OverflowError):
                    issues.append(key+' 题录暂不可用')
                    hits[key]=0
                    blocked.add(url)
        if not rows:
            issues.append('未获得新摘要，使用已核验缓存及本地种子')
        previous=[p for p in (old or {}).get('papers',[]) if p['source']!='文献种子']
        papers=combine(rows+previous)
        groups=themes(papers)
        if not all(x['online'] for x in groups.values()):
            issues.append('部分方向仅有离线种子')
        status='offline' if not rows else 'partial' if issues else 'ok'
        out=dict(schema=SCHEMA,as_of=now.date().isoformat(),generated_at=now.isoformat(),
                 status=status,issues=issues,hits=hits,papers=papers,themes=groups)
        out['checksum']=store.record_digest(out)
        store.atomic_json(path,out)
        return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--offline',action='store_true',help='use the verified cache, or local seeds')
    group.add_argument('--refresh',action='store_true',help='ignore the 24-hour cache')
    result=run(**vars(parser.parse_args()))
    print(json.dumps(dict(status=result['status'],count=len(result['papers']),
                          queries=result['hits'],issues=result['issues']),ensure_ascii=False))


if __name__=='__main__':
    main()
