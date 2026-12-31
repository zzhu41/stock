"""Minimal read-only market snapshot collector. See QUOTES.md for timing rules."""
import argparse
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
import sys

from market_data import fetch_realtime
from signal_store import atomic_json, file_lock, now_local, trading_day
from v12_live.constants import ASSETS


OUT = Path(__file__).resolve().parents[1] / 'data' / 'rsi_lab' / 'quotes'
SLOTS = ('14:50', '14:51', '14:55', '15:05')
LATE = 'late_close'


def window(moment, slot):
    hhmm = moment.strftime('%H:%M')
    if (hhmm < '15:06' if slot == LATE else hhmm != slot):
        raise ValueError('outside capture window for ' + slot)


def validated(quotes, received, slot):
    if not isinstance(quotes, dict) or set(quotes) != set(ASSETS):
        raise ValueError('expected exactly 11 ETFs')
    day = received.date().isoformat()
    out = {}
    for code in ASSETS:
        q = quotes[code]
        if not isinstance(q, dict) or q.get('date') != day:
            raise ValueError(code + ' wrong quote date')
        stamp = q.get('timestamp')
        if not isinstance(stamp, str):
            raise ValueError(code + ' missing timestamp')
        t = datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
        if t.strftime('%Y-%m-%d %H:%M:%S') != stamp or t.date() != received.date() or t > received:
            raise ValueError(code + ' future, noncanonical or wrong-day timestamp')
        if slot in ('15:05', LATE):
            # Closing prints may stay unchanged for hours. Never call these live fills.
            if stamp[11:] < '15:00:00':
                raise ValueError(code + ' pre-close timestamp on closing proxy')
        elif (received - t).total_seconds() > 30:
            raise ValueError(code + ' stale intraday quote')
        row = dict(date=day, timestamp=stamp)
        for key in ('price', 'open', 'prev_close', 'volume'):
            x = q.get(key)
            if type(x) not in (int, float) or not isfinite(x) or x <= 0:
                raise ValueError(code + ' invalid ' + key)
            row[key] = x
        out[code] = row
    return out


def collect(slot=None, *, root=OUT, clock=now_local, calendar=trading_day, fetch=fetch_realtime):
    start = clock()
    day = start.date().isoformat()
    trade = calendar(day)
    if trade is False:
        return dict(date=day, status='closed')
    slot = slot or start.strftime('%H:%M')
    if slot not in SLOTS + (LATE,):
        raise ValueError('not a scheduled capture minute')
    window(start, slot)
    folder = Path(root) / day
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = slot.replace(':', '')
    path = folder / (key + '.json')

    def check_time():
        now = clock()
        if now.date() != start.date() or now < start:
            raise ValueError('capture date changed or clock moved backwards')
        window(now, slot)
        return now

    with file_lock(folder / ('.' + key + '.lock')):
        if path.exists():
            saved = json.loads(path.read_text(encoding='utf-8'))
            t = datetime.fromisoformat(saved['received_at'])
            if saved['date'] != day or t.date() != start.date() or saved['slot'] != slot:
                raise ValueError('stored snapshot metadata mismatch')
            window(t, slot)
            validated(saved['quotes'], t, slot)
            return dict(date=day, slot=slot, status='exists')
        raw = fetch(ASSETS, detailed=True)
        received = check_time()
        quotes = validated(raw, received, slot)
        item = dict(schema=1, date=day, timezone='Asia/Shanghai', slot=slot,
                    started_at=start.isoformat(), received_at=received.isoformat(),
                    source='qt.gtimg.cn', calendar='published' if trade else 'unknown',
                    kind='close_proxy' if slot in ('15:05', LATE) else 'intraday',
                    scheduled=slot!=LATE, quotes=quotes)
        atomic_json(path, item, validator=check_time)
        return dict(date=day, slot=slot, status='saved', count=len(quotes),
                    calendar=item['calendar'], kind=item['kind'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--slot', choices=SLOTS)
    selection.add_argument('--late-close', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = collect(LATE if args.late_close else args.slot)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        print('capture failed: %s: %s' % (type(exc).__name__, exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
