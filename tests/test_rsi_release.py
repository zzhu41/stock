import json
import tempfile
from datetime import datetime
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from rsi_lab import ops,cycle,deploy,service
import push_signal
from tests import test_daily_delivery as delivery


class ReleaseTests(TestCase):
    def test_per_part_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            delivery.store.publish(delivery.MultiGroupDeliveryTests.PRIMARY_TEXT,delivery.DATE,'513120',None,Path(folder))
            with patch.object(push_signal,'load_targets',return_value=[('https://example.invalid',None)]), \
                 patch.object(push_signal.urllib.request,'urlopen',side_effect=[
                     delivery.Response(0),delivery.Response(300005),delivery.Response(0)]) as send:
                self.assertEqual(push_signal.main(folder,now=delivery.NOW,sleeper=lambda _:None),1)
                self.assertEqual(push_signal.main(folder,now=delivery.NOW,sleeper=lambda _:None),0)
                self.assertEqual(send.call_count,3)
                self.assertIn('今日操作',json.loads(send.call_args.args[0].data)['markdown']['title'])

    def test_cron_preserved(self):
        old=b'1 2 * * * echo before\n'
        new=deploy.edit(old)
        self.assertEqual(deploy.edit(new),new)
        self.assertEqual(deploy.edit(new,True),old)
        with self.assertRaises(RuntimeError):
            deploy.edit(new.replace(b'46 14',b'47 14'))

    def test_scope(self):
        self.assertTrue(all(service.JOBS[n][1] not in ('daily_job','push_signal','record')
                            for _,n in deploy.SCHEDULE))

    def test_warehouse_integrity(self):
        with tempfile.TemporaryDirectory() as temp, ops.database(Path(temp)) as db:
            ops.archive(db,'x','2027-01-04',{'v':1})
            ops.archive(db,'x','2027-01-04',{'v':1})
            with self.assertRaises(ValueError):
                ops.archive(db,'x','2027-01-04',{'v':2})
            first=cycle.proposal(db)
            self.assertEqual(len(first),4)
            for j,item in enumerate(first):
                db.execute('insert into trials(name,spec,status,family) values(?,?,?,?)',
                           (str(j),ops.encode(item),'淘汰',item['family']))
            self.assertFalse(any(p in first for p in cycle.proposal(db)))

    def test_monthly_approval(self):
        high={'cagr':.51,'mdd':.17}
        base={k:high for k in ('close1','close11','open11')}
        self.assertFalse(cycle.grade(base,base))
        self.assertTrue(cycle.grade(dict(base,open11=dict(high,mdd=.18)),base))
        self.assertTrue(cycle.grade(dict(base,close1=dict(high,cagr=.49)),base))
        with self.assertRaises(ValueError):
            cycle.factory({'override':'bad'})

    def test_only_prior_breadth(self):
        from rsi_lab.breadth import read_breadth
        day='2027-02-01'
        snap=dict(date=day,committed_at=day+'T14:50:22+08:00')
        ma=dict(above=20,eligible=100,ratio=.2)
        hub=dict(slot='intraday',as_of=day,generated_at=day+'T14:48:02+08:00',
                 oldest_quote=day+' 14:45:59',latest_quote=day+' 14:47:00',coverage_ok=True,
                 breadth=dict(quoted=100,total=101,up=5,down=90,flat=5,ma20=ma,ma60=ma),
                 history=[dict(date='2027-01-%02d'%i,ma20=.3,ma60=.4,eligible20=100,eligible60=100)
                          for i in range(1,21)])
        self.assertTrue(read_breadth(hub,snap)['weak'])
        self.assertIsNone(read_breadth(dict(hub,slot='close'),snap))
        self.assertIsNone(read_breadth(dict(hub,generated_at=day+' 14:51:00'),snap))
        self.assertIsNone(read_breadth(dict(hub,history=hub['history'][:-1]),snap))
        self.assertIsNone(read_breadth(dict(hub,coverage_ok=False),snap))

    def test_trusted_valuation_only(self):
        from v14 import fairvalue
        from signal_store import atomic_json
        code='513100'
        day='2027-01-04'
        q={code:{'timestamp':day+' 14:50:00'}}
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            self.assertEqual(fairvalue.read(q,day,d),{})
            atomic_json(d/'providers.json',{code:'example'})
            row=dict(provider='example',verified=True,iopv=1.,iopv_at=day+'T14:49:14+08:00',
                     received_at=day+'T14:49:51+08:00')
            def load(**changes):
                atomic_json(d/(day+'.json'),dict(date=day,basis='CNY_per_share',values={code:dict(row,**changes)}))
                return fairvalue.read(q,day,d)
            self.assertTrue(load()[code]['iopv_trusted'])
            self.assertFalse(load(received_at=day+'T14:50:03+08:00'))
            self.assertFalse(load(verified=False))
            self.assertFalse(load(provider='other'))
            self.assertFalse(load(iopv_at=day+'T14:48:01+08:00'))
