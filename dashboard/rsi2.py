"""Project only the three signed, public RSI2 report files. No account I/O or evaluation."""
from datetime import date, datetime
import json
import math
import re

import signal_store as store
from v12_live.constants import ASSETS

ROOT = store.ROOT / 'data' / 'rsi2'
FAMILIES = ('trend', 'reversal', 'volatility', 'breadth', 'liquidity')
STATUSES = ('旁路观察', '淘汰', '储备', '暂停', '待复核')
SCENARIOS = ('close1', 'close11', 'open11', 'lag11', 'cash11', 'dev', 'validation', 'recent')
MODEL = re.compile(r's2_[a-f0-9]{16}')
PAPER = re.compile(r'p[a-f0-9]{12}')
LINK = re.compile(
    r'https://(?:doi\.org/10\.[0-9]{4,9}/[a-zA-Z0-9._:;()+%/-]+|'
    r'arxiv\.org/abs/[0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?|www\.nber\.org/papers/w[0-9]+)')
PRIVATE = re.compile(r'://|token|secret|webhook|password|signature|authorization|bearer\s|'
                     r'(?:^|\s)/[\w.]+/|/(?:root|tmp|etc|home|var|data)/|\.\./|[a-zA-Z0-9_=-]{40}|'
                     r'<[a-z!/]|[\x00-\x08\x0b-\x1f]', re.I)


def _text(x, limit=256):
    if isinstance(x, str) and not PRIVATE.search(x):
        return x[:limit]


def _id(x, pattern=MODEL):
    if isinstance(x, str) and pattern.fullmatch(x):
        return x


def _array(xs, limit):
    return xs[:limit] if isinstance(xs, list) else []


def _labels(xs):
    return [s for s in (_text(x) for x in _array(xs,16)) if s]


def _num(x):
    if type(x) in (float, int) and math.isfinite(x):
        return x


def _num_map(d, fields):
    return {k:_num(d.get(k)) for k in fields}


def _date(x):
    try:
        return date.fromisoformat(x).isoformat()
    except (TypeError,ValueError):
        return None


def _moment(x):
    try:
        return datetime.fromisoformat(x).isoformat(timespec='seconds')
    except (TypeError,ValueError):
        return None


def _stats(d):
    return {key:_num_map(d[key],('total' if key=='recent' else 'cagr','mdd'))
            for key in SCENARIOS if isinstance(d.get(key),dict)}


def _candidate(c):
    formula = _text(c.get('formula'),1024)
    result = dict(id=c['id'], family=c['family'], name=_text(c.get('name'),90),
                  born=_date(c.get('born')), formula=formula, score=_num(c.get('score')),changes=_num(c.get('changes')),
                  parents=[k for k in _array(c.get('parents'),8) if _id(k)],
                  paper_ids=[k for k in _array(c.get('paper_ids'),12) if _id(k,PAPER)],
                  hypothesis=_text(c.get('hypothesis'),420),
                  metrics=_stats(c.get('metrics') or {}), reason=_text(c.get('reason'),420))
    result['method'] = c['mode'] if c.get('mode') in ('发明','变异','交叉') else None
    result['status'] = c['status'] if c.get('status') in STATUSES else None
    return result


def research(d):
    r=d.get('researcher') or {}
    candidates = [_candidate(c) for c in _array(d.get('candidates'),256)
                  if isinstance(c,dict) and _id(c.get('id')) and c.get('family') in FAMILIES]
    return dict(as_of=_date(d.get('as_of')), round=_text(d.get('round'),40), through=_date(d.get('through')),
                generation=_num(d.get('generation')), notice=_labels(d.get('notice')),
                researcher=dict(name=_text(r.get('name'),80),budget=_num(r.get('budget')), notes=_labels(r.get('notes')),
                                family_weights=_num_map(r.get('family_weights') or {},FAMILIES)),
                candidates=candidates, active=[k for k in _array(d.get('active'),64) if _id(k)],
                baseline=_stats(d.get('baseline') or {}))


def papers(d):
    rows=[]
    for p in _array(d.get('papers'),160):
        if not (isinstance(p,dict) and _id(p.get('id'),PAPER) and p.get('family') in FAMILIES):
            continue
        url=p.get('url')
        if not isinstance(url,str) or len(url)>320 or not LINK.fullmatch(url) or PRIVATE.search(url[8:]):
            url=None
        title=_text(p.get('title'),320)
        if title:
            rows.append(dict(id=p['id'],title=title,family=p['family'],year=_num(p.get('year')),
                             source=_text(p.get('source'),40),url=url,
                             summary=_text(p.get('summary'),420),hypothesis=_text(p.get('hypothesis'),420),
                             abstract_available=p.get('abstract_available') is True))
    return dict(as_of=_date(d.get('as_of')), status=_text(d.get('status'),20),
                issues=_labels(d.get('issues')),papers=rows)


def _asset(code):
    if code in ASSETS+('CNY',):
        return code


def _account(key,a):
    result=dict(id=key, name=_text(a.get('name'),90), mode=a['mode'], date=_date(a.get('date')),born=_date(a.get('born')),
                reason=_text(a.get('reason')),action=_text(a.get('action'),48), target=_asset(a.get('target')),
                baseline_target=_asset(a.get('baseline_target')),events=[],
                **_num_map(a,('factor','risk','baseline_risk')))
    if a['mode']=='forward':
        result.update(_num_map(a,('nav','drawdown','max_drawdown','baseline_nav','baseline_drawdown')))
        result['start_date']=_date(a.get('start_date'))
        events=a.get('events')
        if isinstance(events,list):
            result['events']=[dict(day=_date(e.get('day')), target=_asset(e.get('target')),baseline_target=_asset(e.get('baseline_target')),
                                   **_num_map(e,('ret','risk','nav','baseline_nav','baseline_ret','baseline_risk')))
                              for e in events[-4000:] if isinstance(e,dict) and _date(e.get('day'))]
    return result


def lane(d):
    acc=d.get('accounts') or {}
    rows=[_account(k,a) for k,a in list(acc.items())[:64] if _id(k) and isinstance(a,dict)
          and a.get('mode') in ('preview','forward')]
    errors={k:_text(v) for k,v in list((d.get('errors') or {}).items())[:64]
            if (k=='global' or _id(k)) and _text(v)}
    return dict(date=_date(d.get('date')),published_at=_moment(d.get('published_at')),
                status=_text(d.get('status'),24),accounts=rows,errors=errors)


def report(root=ROOT):
    """Read fixed paths only. Each file is validated and isolated from the other two."""
    payload=dict(today=store.now_local().date().isoformat(),missing=[])
    for name,project in (('research',research),('papers',papers),('lane',lane)):
        try:
            path=root/(name+'.json')
            if path.is_symlink() or path.stat().st_size>16*1024*1024:
                raise ValueError('invalid report')
            raw=json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(raw,dict) or raw.get('checksum')!=store.record_digest(raw):
                raise ValueError('invalid report')
            payload[name]=project(raw)
        except (OSError,ValueError,TypeError,OverflowError,AttributeError,RecursionError):
            payload['missing'].append(name)
            payload[name]={}
    return payload
