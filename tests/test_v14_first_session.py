"""Offline first-session test, including the post-commit V14 input archive.

Use only the frozen public seed and synthetic later bars. No current account,
completed cache, network service, system scheduler or real sender is needed.
"""
from contextlib import ExitStack, redirect_stdout
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import daily_extras
import daily_job
import shadow_v92
import signal_daily
import signal_store as store
from rsi_lab import capture, observe
from v10_live import runtime as legacy
from v12_live.constants import ASSETS
from v14 import CURRENCY, NAMES, runtime


def synthetic_market(seed, day):
    """Make a trending Nasdaq, no corporate actions, and 11 synchronous quotes."""
    sessions = []
    when = date.fromisoformat(seed['end']) + timedelta(days=1)
    while when.isoformat() <= day:
        if store.trading_day(when.isoformat()):
            sessions.append(when.isoformat())
        when += timedelta(days=1)
    assert sessions[-1] == day
    state = dict(calendar=sessions[:-1], last_completed=sessions[-2],
                 seed_manifest_sha256=seed['manifest_hash'], assets={})
    meta = dict(signal_date=day, provisional_date=day, completed_through=sessions[-2],
                seed_manifest_sha256=seed['manifest_hash'], receipts={}, quote_timestamps={})
    view = dict(calendar=[r[0] for r in seed['raw']['510300']] + sessions,
                histories={}, raw_histories={}, actions={}, metadata=meta)
    quotes = {}
    for code in ASSETS:
        # Distinct non-zero fluctuations avoid a zero-volatility special case.
        _, _, price, vol = seed['raw'][code][-1]
        index = seed['tr'][code][-1][2]
        raw, tr, actions = [], [], {}
        for i, d in enumerate(sessions):
            old = price
            drift = .005 if code=='513100' else -.001
            price *= 1 + drift + (.0005 if i%2 else -.0005)
            index *= price / old
            raw.append((d, old, price, vol))
            tr.append((d, index, index, vol))
            actions[d] = dict(split_ratio=1., cash_per_old_share=0., verification='test')
        state['assets'][code] = dict(raw=raw[:-1], tr=tr[:-1],
                                     actions={d:actions[d] for d in sessions[:-1]})
        meta['quote_timestamps'][code] = stamp = day+' 14:50:01'
        meta['receipts'][code] = {}
        quotes[code] = dict(date=day, timestamp=stamp, price=price, open=old,
                            prev_close=old, volume=vol)
        view['actions'][code] = actions
        view['raw_histories'][code] = seed['raw'][code] + raw
        view['histories'][code] = [(d,o,c,c,c,v) for d,o,c,v in seed['tr'][code]+tr]
    return quotes, view, state


class FirstSession(TestCase):
    def test_first_session_from_primary_commit(self):
        day = '2027-01-04'
        self.assertIs(store.trading_day(day), True)
        self.assertFalse(store.trading_day('2027-01-01'))
        seed = capture.data._load_seed()
        with ExitStack() as ctx:
            root = Path(ctx.enter_context(TemporaryDirectory()))
            signals = root/'signals'
            snapshots = root/'daily'
            now = datetime.fromisoformat('2026-12-31T14:50:24')
            quotes, view, state = synthetic_market(seed, '2026-12-31')

            def replace(module, key, *args, **kwargs):
                return ctx.enter_context(patch.object(module, key, *args, **kwargs))

            # Avoid even reading the private default journal or valuation hub.
            load, archive, read = store.load_journal, capture.archive, store.read_json

            def checked_read(path, default=None):
                path = Path(path).resolve()
                if path == (store.ROOT/'data/market_hub/latest.json').resolve():
                    return {}
                if root not in path.parents and path != store.ROOT/'calendars/sse.json':
                    raise AssertionError('read outside fixture: ' + str(path))
                return read(path, default)

            replace(store, 'read_json', checked_read)
            replace(store, 'load_journal', lambda directory=signals: load(directory))
            replace(store, 'SIGNALS', signals)
            replace(store, 'now_local', lambda: now)
            replace(signal_daily, 'SIGNAL_DIR', str(signals))
            replace(shadow_v92, 'PORTFOLIO', str(root/'absent.json'))
            replace(runtime, 'ROOT', root/'v14')
            replace(runtime, 'OFFICIAL', root/'official')
            replace(runtime, 'stamp', lambda: now.replace(tzinfo=store.TZ))
            replace(legacy, 'runtime_clock', lambda fixed=None: lambda: now)
            replace(capture, 'market', lambda: (seed,state))
            replace(capture, 'archive', lambda payload: archive(payload, snapshots))
            replace(signal_daily, 'fetch_realtime', lambda **kw: quotes)
            replace(daily_extras, '_collect_inputs', lambda *a,**kw: {
                'view':dict(ok=True,value=view), 'qvix':dict(ok=True,value=''),
                'premium':dict(ok=True,value=[])})
            replace(signal_daily, 'prepare_versions', lambda q,d,stage,now=None:
                    daily_extras.collect(dict(quotes=q,date=d,state_dir=str(stage))))
            network = ctx.enter_context(patch('urllib.request.urlopen',side_effect=AssertionError('offline')))
            child = replace(daily_job, 'run_child', side_effect=AssertionError('no external jobs'))
            spawn = ctx.enter_context(patch('subprocess.Popen',side_effect=AssertionError('no processes')))
            ctx.enter_context(redirect_stdout(StringIO()))
            # Pre-existing R2 starts on a different day from all five new accounts.
            signal_daily.main(now=now)
            previous = load(signals)
            self.assertEqual(previous['date'],'2026-12-31')
            self.assertEqual(previous['target'],'513100')
            self.assertFalse(runtime.ROOT.exists())

            now = datetime.fromisoformat(day+'T14:50:24')
            quotes, view, state = synthetic_market(seed,day)
            self.assertEqual(state['last_completed'],'2026-12-31')
            # Exercise real generation and the post-commit archive. Deliver never sends.
            self.assertEqual(daily_job.run_job(signals, generate=signal_daily.main, deliver=lambda:0),0)
            journal = load(signals)
            before = (signals/'daily_state.json').read_bytes()
            self.assertEqual(journal['date'],day)
            self.assertEqual(set(journal['updated_accounts']),set(store.ACCOUNT_FILES))
            self.assertEqual(journal['primary_version'],'V12-R2')
            self.assertEqual(store.primary_target(journal),'513100')
            self.assertNotIn('V14',journal['text'])
            main = journal['account_states'][store.PRIMARY_ACCOUNT]
            self.assertEqual(main['start_date'],'2026-12-31')
            self.assertGreater(main['nav'],1.)
            self.assertEqual(set(main['data_metadata']['today_actions']),set(ASSETS))
            official = runtime.read(runtime.OFFICIAL/(day+'.json'))
            self.assertEqual(official['signal_id'],journal['signal_id'])
            self.assertEqual(official['quotes'],quotes)

            # Simulate a lost mirror after the atomic main checkpoint.
            self.assertEqual(main['data_metadata']['official_quotes'],quotes)
            (runtime.OFFICIAL/(day+'.json')).rename(runtime.OFFICIAL/'mirror-backup.json')
            result = runtime.run()
            self.assertEqual(runtime.read(runtime.OFFICIAL/(day+'.json')),official)
            self.assertEqual(result['date'],day)
            self.assertEqual(result['mode'],'forward')
            self.assertEqual(result['signal_id'],journal['signal_id'])
            self.assertEqual(set(result['accounts']),set(NAMES))
            for acct in result['accounts'].values():
                self.assertEqual(acct['start_date'],day)
                self.assertEqual(acct['nav'],1.)
                self.assertEqual(len(acct['events']),1)
            self.assertEqual(result['accounts']['R2']['target'],'513100')
            self.assertEqual(result['accounts']['v14']['target'],CURRENCY)
            # Model the separate RSI cron retry. It must reuse the first sealed snapshot.
            now += timedelta(minutes=1)
            self.assertEqual(capture.archive(capture.build(journal,day,runtime.stamp(),seed,state)),
                             'unchanged')
            saved = capture.verify(snapshots/(day+'.json'),day)
            self.assertEqual(observe.predict(saved)['target'],journal['target'])
            self.assertEqual(runtime.run(),result)
            self.assertEqual((signals/'daily_state.json').read_bytes(),before)
            self.assertFalse((signals/'delivery.json').exists())
            network.assert_not_called()
            child.assert_not_called()
            spawn.assert_not_called()
