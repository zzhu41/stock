"""As-of data and paired observations. These outputs cannot promote a strategy."""
from datetime import datetime,timedelta
import json
import signal_store as store
from . import capture, quotes
from .observe import ROOT,VERSION,previous,tick,label


def summarize(day):
    folder = ROOT/VERSION
    earliest = datetime.fromisoformat('2027-01-04')
    end = datetime.fromisoformat(day)
    counts = {s:0 for s in quotes.SLOTS}
    cards = intervals = expected = wide_cards = 0
    issues = []
    values = {k:[] for k in ('market','target','either','wide')}
    for j in range((end-earliest).days+1):
        d = (earliest+timedelta(days=j)).date().isoformat()
        if store.trading_day(d) is not True:
            continue
        expected += 1
        errors = []
        for slot in quotes.SLOTS:
            try:
                tick(d,slot)
                counts[slot] += 1
            except (TypeError,ValueError,KeyError):
                errors.append(slot)
        card = store.read_json(folder/'cards'/(d+'.json'))
        if card and store.record_digest(card)==card.get('checksum') and card['snapshot']==capture.verify(
                capture.OUT/(d+'.json'),d)['checksum']:
            cards += 1
            wide_cards += int('wide' in card['veto'])
        else:
            errors.append('no valid card')
        outcome = store.read_json(folder/'outcomes'/(d+'.json'))
        if outcome:
            if outcome['checksum']!=store.record_digest(outcome):
                raise ValueError('damaged outcome')
            p = previous(d)
            pred = store.read_json(folder/'cards'/(p+'.json'))
            replay = label(p,d,pred)
            if any(outcome[k]!=v for k,v in replay.items()):
                raise ValueError('outcome differs from archived quotes')
            intervals += 1
            for k,v in values.items():
                if outcome['disagreement'].get(k):
                    v.append(outcome['paired_cash_minus_target'][k])
        elif expected>1:
            errors.append('unscored interval ending today')
        if errors:
            issues.append(dict(day=d,missing=errors))
    return dict(as_of=day,version=VERSION,scheduled_sessions=expected,coverage=counts,
        cards=cards,wide_cards=wide_cards,scored=intervals,issues=issues,
        cash_minus_etf_one_day_gross={k:dict(disagreements=len(v),avoided_loss=sum(x>0 for x in v),
            missed_gain=sum(x<0 for x in v),mean=sum(v)/len(v) if v else None) for k,v in values.items()},
        promotion=False)


def refresh(day):
    report = summarize(day)
    store.atomic_json(ROOT/VERSION/'coverage.json',report)
    return report


if __name__=='__main__':
    print(json.dumps(refresh(store.now_local().date().isoformat()),indent=2))
