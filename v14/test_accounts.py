"""Offline synthetic and archived-close checks. No writes to official histories."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import signal_store as store
from rsi_lab import capture
from v12_live.constants import ASSETS
from v12_live.policy import latest_features
from v12_live.profile import load_profile
from research.guard_20261231.study import market, cash, e
from . import ledger, runtime, CURRENCY, NAMES
from .policy import Strategy


class TestAccounts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed,cls.state = capture.market()
        cls.cfg = load_profile()['config']
        cls.m = market()

    def test_every_account_matches_the_costed_frozen_engine(self):
        # This is a historical equivalence test, not simulated forward performance.
        # Trusted fair value equals price in this fixture ONLY, to test the pure model.
        state = self.state
        m = self.m
        for name in NAMES:
            checkpoints = e.decisions(m,'close',name,cash.START,factory=Strategy)
            marks = cash.execute(m,checkpoints,'close')
            returns = cash.returns(marks,1)
            old = None
            for s,path,r in zip(checkpoints,marks,returns):
                day=s.date
                quotes = {c:dict(price=next(x[2] for x in state['assets'][c]['raw'] if x[0]==day),
                                 timestamp=day+' 14:50:01') for c in ASSETS}
                actions = {c:state['assets'][c]['actions'][day] for c in ASSETS}
                fair = {c:dict(iopv=quotes[c]['price'],iopv_trusted=True,
                               iopv_at=day+' 14:50:00') for c in ledger.CROSS}
                actual = ledger.decide(name,self.cfg,m.d,m.dates[:s.i+1],old,state,quotes,actions,fair)
                self.assertEqual(actual['target'],path['position'],(day,name))
                self.assertAlmostEqual(actual['last_return'],r,places=11,msg=(day,name))
                self.assertAlmostEqual(actual['risk_weight'],path['risk'],places=11,msg=(day,name))
                self.assertAlmostEqual(actual['events'][-1]['turnover'],path['turnover'],places=11)
                old = actual
            self.assertEqual(len(old['events']),len(checkpoints))

    def test_stale_valuation_no_new_buys(self):
        m=self.m
        i=m.dates.index('2026-09-29')
        q={c:dict(price=1.,timestamp='2026-09-29 14:50:35') for c in ASSETS}
        disabled=ledger.decide('v14',self.cfg,m.d,m.dates[:i+1],None,{},q,{}, {})
        self.assertEqual(disabled['intended'],'513100')
        self.assertEqual(disabled['target'],CURRENCY)
        self.assertEqual(disabled['nav'],1.)
        for date,nav,ok in [('2026-09-29 14:50:10',1.,True),('2026-09-29 14:50:10',.5,False),
                            ('2026-09-29 14:50:46',1.,False),('2026-09-28 14:50:00',1.,False)]:
            hub={'513100':dict(iopv_at=date,iopv_trusted=True,iopv=nav)}
            self.assertEqual(ledger.premium_check('513100',m.d,i,q,hub)[0],ok)

    def test_ex_date_and_missing_action(self):
        c='511880'
        old=dict(events=[dict(date='2026-12-28')],units={c:1.},settled={})
        state=deepcopy(self.state)
        q={c:dict(price=100.)}
        a={c:dict(split_ratio=2.,cash_per_old_share=1.,verification='test')}
        today='2026-12-30'
        expected=state['assets'][c]['actions']['2026-12-29']['cash_per_old_share']
        raw=next(x[2] for x in state['assets'][c]['raw'] if x[0]=='2026-12-29')
        nav,w,actions,settled=ledger.value(old,state,q,a,today)
        self.assertAlmostEqual(nav,(1+expected/raw)*201.)
        self.assertEqual(settled[c],[2.,1.])
        self.assertEqual(w,{c:1.})
        del state['assets'][c]['actions']['2026-12-29']
        with self.assertRaises(ValueError):
            ledger.value(old,state,q,a,today)

    def fixture(self):
        day='2027-01-04'
        state=deepcopy(self.state)
        quotes,actions,assets={},{},{}
        # Use synthetic dated prices derived entirely from completed history.
        for c in ASSETS:
            series=state['assets'][c]
            prior=self.seed['tr'][c]+series['tr']
            px=series['raw'][-1][2]
            vol=series['raw'][-1][3]
            quote=dict(price=px,open=px,prev_close=px,volume=vol,date=day,timestamp=day+' 14:50:12')
            quotes[c]=quote
            actions[c]=dict(split_ratio=1.,cash_per_old_share=0.,verification='test')
            closes=[(x[0],x[2],x[3]) for x in prior]+[(day,prior[-1][2],vol)]
            feat=latest_features(closes,day,c)
            feat.update(tr_mark=prior[-1][2],implied_seed_volume=vol,
                        timestamp=day+'T14:50:12+08:00',ma5=0.,ma20=0.)
            assets[c]=feat
        snapshot=dict(date=day,assets=assets,signal_id='fixture')
        meta=dict(today_actions=actions,quote_timestamps={c:q['timestamp'] for c,q in quotes.items()})
        main=dict(data_metadata=meta,holding='513100',last_date=day)
        journal=runtime.signed(dict(signal_id='fixture',primary_version=store.PRIMARY_VERSION,date=day,
                                  updated_accounts=[store.PRIMARY_ACCOUNT],
                                  account_states={store.PRIMARY_ACCOUNT:main}))
        return day,state,quotes,journal,snapshot

    def isolated(self,stack):
        day,state,quotes,journal,snapshot=self.fixture()
        root=Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(runtime,'ROOT',root/'v14'))
        stack.enter_context(patch.object(runtime,'OFFICIAL',root/'official'))
        stack.enter_context(patch.object(capture,'market',return_value=(self.seed,state)))
        stack.enter_context(patch.object(capture,'build',return_value=snapshot))
        stack.enter_context(patch.object(capture,'archive'))
        stack.enter_context(patch.object(store,'load_journal',return_value=journal))
        stack.enter_context(patch.object(runtime,'stamp',return_value=datetime.fromisoformat(day+'T14:50:30+08:00')))
        return day,quotes,journal

    def test_preview_idempotence_and_failure_safety(self):
        with ExitStack() as stack:
            day,quotes,journal=self.isolated(stack)
            preview=runtime.run(preview=True)
            self.assertEqual(preview['mode'],'preview')
            self.assertIsNone(preview['accounts']['v14']['nav'])
            self.assertFalse((runtime.ROOT/'book.json').exists())
            with self.assertRaises(ValueError):
                runtime.run()
            runtime.save_inputs(quotes,journal)
            runtime.save_inputs(quotes,journal)
            current=runtime.run()
            self.assertEqual(current,runtime.run())
            self.assertEqual(runtime.public_view(),current)
            self.assertEqual(set(current['accounts']),set(NAMES))
            for data in current['accounts'].values():
                self.assertEqual(len(data['events']),1)
                self.assertAlmostEqual(data['nav'],1.)
                self.assertNotIn('units',data)
            (runtime.ROOT/'book.json').write_text('{}')
            with self.assertRaises(ValueError):
                runtime.run()

    def test_cutoff_and_expiry(self):
        with ExitStack() as stack:
            day,quotes,journal=self.isolated(stack)
            runtime.save_inputs(quotes,journal)
            for moment in ('14:53:14','14:56:00'):
                with patch.object(runtime,'stamp',return_value=datetime.fromisoformat(day+'T'+moment+'+08:00')):
                    with self.assertRaises(ValueError):
                        runtime.run()
            self.assertFalse((runtime.ROOT/'book.json').exists())

    def test_quote_mismatch(self):
        with ExitStack() as stack:
            day,quotes,journal=self.isolated(stack)
            quotes['159915']['price']*=2
            runtime.save_inputs(quotes,journal)
            with self.assertRaises(ValueError):
                runtime.run()
            self.assertFalse((runtime.ROOT/'book.json').exists())

    def test_final_commit_rechecks_clock(self):
        with ExitStack() as stack:
            day,quotes,journal=self.isolated(stack)
            runtime.save_inputs(quotes,journal)
            times=[datetime.fromisoformat(day+'T'+t+'+08:00') for t in
                   ('14:50:20','14:50:21','14:50:22','14:50:23','14:55:00')]
            with patch.object(runtime,'stamp',side_effect=times):
                with self.assertRaises(ValueError):
                    runtime.run()
            self.assertFalse((runtime.ROOT/'book.json').exists())

    def test_same_holding_cannot_increase_without_valid_price(self):
        c='513100'
        m=self.m
        i=m.dates.index('2026-09-29')
        q={k:dict(price=1.,timestamp='2026-09-29 14:50:12') for k in ASSETS}
        fair={c:dict(iopv_at=q[c]['timestamp'],iopv=1.,iopv_trusted=True)}
        old=ledger.decide('v14',self.cfg,m.d,m.dates[:i+1],None,{},q,{},fair)
        self.assertEqual(old['target'],c)
        action=dict(split_ratio=1.,cash_per_old_share=0.,verification='test')
        actions={k:action for k in ASSETS}
        old['units']={c:.3,'511880':.7}
        state={'calendar':['2026-09-29'],'assets':{k:dict(actions={},raw=[]) for k in ASSETS}}
        result=ledger.decide('v14',self.cfg,m.d,m.dates[:i+2],old,state,q,actions,{})
        self.assertEqual(result['target'],c)
        self.assertGreater(result['desired_risk'],.3)
        self.assertAlmostEqual(result['risk_weight'],.3)
        self.assertEqual(result['events'][-1]['turnover'],0.)
