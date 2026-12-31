"""Record pre-14:55 shadow hypotheses and score only the next session's fresh quote.
Never modifies a portfolio. Measures paired one-interval opportunity costs, not NAV.
"""
import argparse
from datetime import datetime, timedelta
import json

import signal_store as store
from . import capture, quotes

ROOT = capture.OUT.parent
VERSION = 'breadth-v1'
A, OTHER = capture.ASSETS[:7],capture.ASSETS[7:10]


def predict(data):
    rows = data['assets']
    if any(rows[c]['valid']<=0 for c in A+OTHER):
        raise ValueError('not all markets ready')
    target = data['model']['target']
    if target not in A+OTHER:
        raise ValueError('no risk target to evaluate')
    weak = sum(max(rows[c]['mom20'],rows[c]['mom60'])<=0 for c in A)
    leaders = [c for c in OTHER if min(rows[c][k] for k in ('mom20','mom60','score'))>0]
    red = rows['510300']['ma180']<=0 and weak*2>len(A) and not leaders
    triple = not data['model']['locked'] and max(rows[target][k] for k in ('mom20','mom60','score'))<=0
    return dict(version=VERSION,day=data['date'],snapshot=data['checksum'],target=target,
                weak=weak,leaders=leaders,red=red,triple=triple,
                veto={'market':red,'target':triple,'either':red or triple})


def publish(path,record):
    path.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    with store.file_lock(path.parent/'.lock'):
        if path.exists():
            old = store.read_json(path)
            if old['checksum']!=store.record_digest(old) or any(old[k]!=v for k,v in record.items()):
                raise ValueError('record changed')
            return old
        record = dict(record,recorded_at=datetime.now(store.TZ).isoformat())
        record['checksum'] = store.record_digest(record)
        store.atomic_json(path,record)
        return record


def previous(day):
    when = datetime.fromisoformat(day)
    for n in range(1,32):
        d = (when-timedelta(days=n)).date().isoformat()
        trading = store.trading_day(d)
        if trading is None:
            return None
        if trading:
            return d
    return None


def tick(day,slot):
    path = quotes.OUT/day/(slot.replace(':','')+'.json')
    x = store.read_json(path)
    if not x or x.get('date')!=day or x.get('slot')!=slot or not x.get('scheduled'):
        raise ValueError('missing timed data')
    dt = datetime.fromisoformat(x['received_at'])
    if dt.date().isoformat()!=day:
        raise ValueError('quote day')
    quotes.window(dt,slot)
    return quotes.validated(x['quotes'],dt,slot)


def label(prev,today,card):
    if card['day']!=prev or card['version']!=VERSION or card['checksum']!=store.record_digest(card):
        raise ValueError('invalid prediction')
    code = card['target']
    a = tick(prev,'14:55')[code]
    stamp = datetime.fromisoformat(a['timestamp']).replace(tzinfo=store.TZ)
    if datetime.fromisoformat(card['recorded_at'])>=stamp:
        raise ValueError('late prediction')
    b = tick(today,'14:55')[code]
    close = tick(prev,'15:05')[code]['price']
    if abs(b['prev_close']-close)>1e-9:
        raise ValueError('possible corporate action')
    gross = b['price']/a['price']-1
    return dict(version=VERSION,day=today,decision_day=prev,card=card['checksum'],
                target=code,entry=a['price'],exit=b['price'],target_gross=gross,
                paired_cash_minus_target={k:-gross if v else 0. for k,v in card['veto'].items()},
                disagreement=card['veto'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage',choices=('record','settle'))
    stage = parser.parse_args().stage
    today = datetime.now(store.TZ).date().isoformat()
    if store.trading_day(today) is False:
        return 0
    directory = ROOT/VERSION
    if stage=='record':
        data = capture.capture(today)
        snapshot = capture.verify(capture.OUT/(today+'.json'),today)
        path = directory/'cards'/(today+'.json')
        proposal = predict(snapshot)
        if today>='2027-01-04':
            from .breadth import annotate
            # An observed decision cannot be changed by a later data refresh.
            old = store.read_json(path)
            if old:
                if old.get('checksum')!=store.record_digest(old) or old.get('snapshot')!=snapshot['checksum']:
                    raise ValueError('archived decision conflict')
                print(today,stage,'unchanged')
                return 0
            try:
                hub = store.read_json(store.ROOT/'data/market_hub/latest.json')
            except (OSError, ValueError):
                hub = None
            proposal = annotate(proposal,snapshot,hub)
        card = publish(path,proposal)
        print(today,stage,data['status'],card['recorded_at'],card['veto'])
    else:
        from .evidence import refresh
        prev = previous(today)
        card = store.read_json(directory/'cards'/((prev or 'unknown')+'.json'))
        if not card or prev<'2027-01-04':
            refresh(today)
            print(today,stage,'no_previous_forecast')
            return 0
        try:
            result = label(prev,today,card)
        except ValueError as exc:
            refresh(today)
            print(today,stage,'unscored',str(exc))
            return 1
        publish(directory/'outcomes'/(today+'.json'),result)
        refresh(today)
        print(today,stage,'scored')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
