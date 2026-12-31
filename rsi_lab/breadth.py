"""Fourth prospective, non-executing hypothesis. No same-day close lookahead."""
from datetime import datetime
from math import isfinite
from statistics import median

from signal_store import TZ


def moment(value):
    dt=datetime.fromisoformat(value)
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def read_breadth(hub,data):
    day=data['date']
    if not hub or hub.get('as_of')!=day or hub.get('slot')!='intraday':
        return None
    try:
        commit=moment(data['committed_at'])
        end=moment(hub['generated_at'])
        first=moment(hub['oldest_quote'])
        last=moment(hub['latest_quote'])
        if not (first<=last<=end<=commit and (commit-first).total_seconds()<=600):
            return None
        b=hub['breadth']
        if (not hub.get('coverage_ok') or not 0<b['quoted']<=b['total'] or
                b['quoted']<.95*b['total'] or b['up']+b['flat']+b['down']!=b['quoted']):
            return None
        # Never rank a snapshot using the same day's published close.
        history=[r for r in hub['history'] if r['date']<day]
        ref={}
        for k in ('20','60'):
            x=b['ma'+k]
            ratio=x['ratio']
            if (not 0<=ratio<=1 or not .95*b['quoted']<=x['eligible']<=b['quoted']
                    or abs(ratio-x['above']/x['eligible'])>1e-10):
                return None
            valid=[r for r in history if r['eligible'+k]>=.95*b['quoted'] and
                   r['ma'+k] is not None and 0<=r['ma'+k]<=1]
            if len(valid)<20 or [r['date'] for r in valid]!=sorted({r['date'] for r in valid}):
                return None
            ref[k]=dict(ratio=ratio,prior_median=median(r['ma'+k] for r in valid[-20:]),
                        denominator=x['eligible'],last_reference=valid[-1]['date'])
        return dict(generated_at=hub['generated_at'],reference=ref,down=b['down'],up=b['up'],
                    weak=b['down']>b['up'] and all(x['ratio']<x['prior_median'] for x in ref.values()))
    except (TypeError,ValueError,KeyError,ZeroDivisionError,OverflowError):
        return None


def annotate(card,snapshot,hub):
    state=read_breadth(hub,snapshot)
    card['full_market']=state
    if state is not None:
        card['veto']['wide']=bool(state['weak'] and not card['leaders'] and
                                  snapshot['assets']['510300']['ma180']<=0)
    return card
