
from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import signal_store as store
from . import observe as o, researcher as r


class TestEvidence(TestCase):
    def test_missing_market_days(self):
        self.assertEqual(o.previous('2027-01-04'),'2026-12-31')
        self.assertEqual(o.previous('2027-02-15'),'2027-02-04')

    def test_first_write_wins(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp)/'x.json'
            a = o.publish(f,{'key':'original'})
            self.assertEqual(a,o.publish(f,{'key':'original'}))
            with self.assertRaises(ValueError):
                o.publish(f,{'key':'changed'})

    def test_paired(self):
        p,t = '2027-01-04','2027-01-05'
        data = dict(version=o.VERSION,day=p,target='X',recorded_at=p+'T14:54:00+08:00',veto={'market':True})
        def tick(day,slot):
            return {'X':dict(timestamp=day+' 14:55:00',price=2 if day==p else 1.9,prev_close=2)}
        with patch.object(o,'tick',tick):
            data['checksum'] = store.record_digest(data)
            self.assertAlmostEqual(o.label(p,t,data)['paired_cash_minus_target']['market'],.05)
            data['recorded_at']=p+'T14:55:01+08:00'
            data['checksum']=store.record_digest(data)
            with self.assertRaises(ValueError):
                o.label(p,t,data)

    def test_missing_and_split(self):
        p,t = '2027-01-04','2027-01-05'
        data = dict(version=o.VERSION,day=p,target='X',recorded_at=p+'T14:54:00+08:00',veto={'market':True})
        data['checksum']=store.record_digest(data)
        vals={'X':dict(timestamp=p+' 14:55:00',price=1,prev_close=.9)}
        with patch.object(o,'tick',return_value=vals):
            with self.assertRaisesRegex(ValueError,'corporate'):
                o.label(p,t,data)

    def test_disagreement(self):
        rows = {c:dict(valid=1,mom20=-1,mom60=-1,ma180=-1,score=-1) for c in o.A+o.OTHER}
        card = dict(assets=rows,date='2027-01-04',checksum='test',model=dict(target=o.A[0],locked=True))
        self.assertEqual(o.predict(card)['veto'],dict(market=True,target=False,either=True))
        card['model']['locked']=False
        rows[o.OTHER[0]].update(mom20=1,mom60=1,score=1)
        self.assertEqual(o.predict(card)['veto'],dict(market=False,target=True,either=True))

    def test_selection_causal(self):
        a = r.task_scores('exit')
        order=(0,1,2,3)
        first = r.experiment('exit','meta',order,a)
        for value in a[2021][1].values():
            value['scores'] = [100.,0.,0.]
        again = r.experiment('exit','meta',order,a)
        self.assertEqual(first[:3],again[:3])
        for k in ('ranker','chosen','tested'):
            self.assertEqual(first[3][k],again[3][k])
        self.assertTrue(all(len(set(x['tested'].split('|')))==4 for x in first))
