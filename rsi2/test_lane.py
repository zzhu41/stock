"""Synthetic scheduled windows plus independent comparison to costed research traces."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import signal_store as store
from research.guard_20261231.study import market, cash, e
from rsi_lab import capture
from tests.test_v14_first_session import synthetic_market
from v12_live import ledger as primary
from v12_live.policy import decide as primary_decide
from v14 import runtime, ledger

from . import lane
from .formula import engine_id, factory, identity

FIRST = '2027-01-04'
SECOND = '2027-01-05'
TEST = {'expr':['max','weak20','retrace'],'scope':'trend','curve':'sqrt'}


def definition(scope='trend',born='2026-12-31'):
    s = dict(TEST,scope=scope)
    return dict(id=identity(s),name='试验 '+scope,born=born,spec=s)


class LaneTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = capture.data._load_seed()

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.item = definition()
        self.key = self.item['id']
        self.path = self.root/'books'/(self.key+'.json')
        self.activate(self.item)
        self.snapshot(FIRST)
        self.stack.enter_context(patch.object(runtime,'stamp',side_effect=lambda:self.now))
        self.stack.enter_context(patch.object(runtime,'OFFICIAL', self.root/'no_mirror'))
        self.stack.enter_context(patch.object(store,'load_journal',side_effect=lambda:self.journal))
        self.stack.enter_context(patch.object(capture,'market',side_effect=lambda:(self.seed,self.state)))
        self.network = self.stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('offline')))
        self.archive = self.stack.enter_context(patch.object(capture,'archive',side_effect=AssertionError('no production writes')))
        writer = store.atomic_text
        def write_in_fixture(path,*args,**kwargs):
            self.assertIn(self.root,Path(path).resolve().parents)
            return writer(path,*args,**kwargs)
        self.stack.enter_context(patch.object(store,'atomic_text',side_effect=write_in_fixture))

    def tearDown(self):
        self.network.assert_not_called()
        self.archive.assert_not_called()

    def activate(self,*items):
        store.atomic_json(self.root/'active.json',runtime.signed(dict(
            schema=1,engine=engine_id(),items=list(items))))

    def snapshot(self,day,trust=False):
        self.now = datetime.fromisoformat(day+'T14:50:30+08:00')
        quotes,view,self.state = synthetic_market(self.seed,day)
        decision = primary_decide(view['histories'],view['calendar'],day)
        acct = primary.advance(None,decision,view,quotes,day)
        meta = view['metadata']
        meta.update(official_quotes=quotes,today_actions={c:a[day] for c,a in view['actions'].items()})
        if trust:
            meta['verified_values'] = {c:dict(iopv=q['price'],iopv_at=q['timestamp'],
                iopv_trusted=True) for c,q in quotes.items() if c in ledger.CROSS}
        acct['data_metadata'] = meta
        self.journal = runtime.signed(dict(date=day,signal_id='signal_'+day,committed_at=self.now.isoformat(),
            text='fixture',updated_accounts=[store.PRIMARY_ACCOUNT],primary_version=store.PRIMARY_VERSION,
            account_states={store.PRIMARY_ACCOUNT:acct},target=acct['holding']))

    def execute(self,preview=False):
        return lane.run(preview=preview,root=self.root)

    def test_no_backfill_no_birth_date_or_preview_nav(self):
        self.activate(definition(born=FIRST))
        preview = self.execute(True)['accounts'][self.key]
        self.assertEqual(preview['mode'],'preview')
        self.assertIsNone(preview['nav'])
        self.assertIsNone(preview['baseline_nav'])
        self.assertFalse(preview['events'])
        self.execute()
        self.assertFalse(self.path.exists())
        self.snapshot(SECOND)
        real = self.execute()['accounts'][self.key]
        self.assertEqual(real['start_date'],SECOND)
        self.assertEqual(len(real['events']),1)

    def test_reference_warmup_no_valuation_and_retry(self):
        orig = deepcopy(self.journal)
        first = self.execute()
        self.assertEqual(first['errors'],{})
        self.assertEqual(first,self.execute())
        self.assertEqual(first,runtime.read(self.root/'lane.json'))
        pair = first['accounts'][self.key]
        self.assertEqual((pair['target'],pair['baseline_target']),('CNY','CNY'))
        self.assertEqual((pair['nav'],pair['baseline_nav']),(1.,1.))
        self.assertNotIn('units',pair)
        self.assertEqual(orig,self.journal)
        self.snapshot(SECOND,trust=True)
        second = self.execute()['accounts'][self.key]
        self.assertEqual(second['target'],'513100')
        self.assertEqual(len(second['events']),2)
        book=runtime.read(self.path)
        for key in ('candidate','baseline'):
            self.assertAlmostEqual(book[key]['events'][-1]['turnover'],1.)
            self.assertAlmostEqual(book[key]['nav'],1-ledger.FEE)
        self.assertEqual(second,self.execute(True)['accounts'][self.key])

    def test_failed_candidate_and_retirement(self):
        self.execute()
        saved = self.path.read_bytes()
        other = definition('dip')
        invalid = definition('all')
        invalid['id'] = '../outside'
        self.activate(other,invalid)
        self.snapshot(SECOND)
        result = self.execute()
        self.assertIn('global',result['errors'])
        self.assertEqual(set(result['accounts']),{other['id']})
        self.assertEqual(self.path.read_bytes(),saved)
        self.activate(self.item,other)
        self.path.write_text('{}')
        result=self.execute()
        self.assertIn(self.key,result['errors'])
        self.assertEqual(result['accounts'][other['id']]['nav'],1.)
        self.assertEqual(self.path.read_text(),'{}')

    def test_missing_mirror_no_second_fetch(self):
        self.execute()
        self.path.rename(self.root/'lost.json')
        self.snapshot(SECOND)
        result=self.execute()
        self.assertIn(self.key,result['errors'])
        self.assertFalse(self.path.exists())

    def test_reject_expired_and_disagreeing_quotes(self):
        self.now = self.now.replace(minute=55)
        self.assertIn(self.key,self.execute()['errors'])
        self.assertFalse(self.path.exists())
        self.snapshot(FIRST)
        quotes=self.journal['account_states'][store.PRIMARY_ACCOUNT]['data_metadata']['official_quotes']
        quotes['159915']['price'] *= 2
        self.journal=runtime.signed(self.journal)
        self.assertIn(self.key,self.execute()['errors'])
        self.assertFalse(self.path.exists())

    def test_concurrency_before_commit(self):
        original = store.atomic_json
        def swap(path,content,validator=None):
            if path==self.path:
                self.activate()
            return original(path,content,validator=validator)
        with patch.object(store,'atomic_json',side_effect=swap), self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.path.exists())

    def test_invalid_manifest_fails_closed(self):
        self.activate(*[self.item]*5)
        with self.assertRaises(ValueError):
            self.execute()
        store.atomic_json(self.root/'active.json',dict(schema=1,items=[self.item],checksum='bad'))
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.path.exists())

    def test_interrupted_withdrawal_cannot_execute(self):
        state = runtime.signed(dict(engine=engine_id(),records=[dict(self.item,status='停用')]))
        store.atomic_json(self.root/'state.json',state)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.path.exists())
        self.activate()
        self.assertFalse(self.execute()['accounts'])

    def test_corrupt_mirror_is_rebuilt_from_authoritative_book(self):
        first=self.execute()
        prior=self.path.read_bytes()
        (self.root/'lane.json').write_text('{')
        self.assertEqual(self.execute(),first)
        self.assertEqual(self.path.read_bytes(),prior)

    def test_active_removed_and_missing_quote(self):
        self.journal['account_states'][store.PRIMARY_ACCOUNT]['data_metadata'].pop('official_quotes')
        self.journal=runtime.signed(self.journal)
        self.assertIn(self.key,self.execute()['errors'])
        self.assertFalse(self.path.exists())
        self.activate()
        self.assertEqual(self.execute()['accounts'],{})

    def test_changed_release_isolated(self):
        self.execute()
        saved=self.path.read_bytes()
        self.snapshot(SECOND)
        with patch.object(lane,'release',return_value='different'):
            self.assertIn(self.key,self.execute()['errors'])
        self.assertEqual(self.path.read_bytes(),saved)

    def test_final_freshness(self):
        old=store.atomic_json
        def late(path,content,validator=None):
            if path==self.path:
                self.now = self.now.replace(minute=55)
            return old(path,content,validator=validator)
        with patch.object(store,'atomic_json',side_effect=late):
            self.assertIn(self.key,self.execute()['errors'])
        self.assertFalse(self.path.exists())


class Alignment(TestCase):
    def test_costed_position_weights_and_cash_paths(self):
        m = market()
        _,state=capture.market()
        for scope in ('all','trend','rank','dip'):
            spec=definition(scope)['spec']
            for blocked in (False,True):
                steps=e.decisions(m,'close','v14',cash.START,factory=factory(spec,blocked=blocked))
                path=cash.execute(m,steps,'close')
                old=None
                for s,x,r in zip(steps,path,cash.returns(path,1)):
                    day=s.date
                    quotes={c:dict(price=next(row[2] for row in a['raw'] if row[0]==day),
                                   timestamp=day+' 14:50:05') for c,a in state['assets'].items()}
                    acts={c:a['actions'][day] for c,a in state['assets'].items()}
                    # Same-date synthetic fair values are exclusively a parity fixture.
                    fair={} if blocked else {c:dict(iopv=quotes[c]['price'],iopv_at=day+' 14:50:00',
                                                     iopv_trusted=True) for c in ledger.CROSS}
                    actual=lane.decide(spec,old,m.cfg,m.d,m.dates[:s.i+1],state,quotes,acts,fair)
                    self.assertEqual(x['position'],actual['target'],(scope,blocked,day))
                    self.assertAlmostEqual(r,actual['events'][-1]['ret'],places=11)
                    self.assertAlmostEqual(x['risk'],actual['risk_weight'],places=11)
                    self.assertAlmostEqual(x['turnover'],actual['events'][-1]['turnover'],places=11)
                    old=actual
