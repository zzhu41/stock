"""Validation of causal selection, immutable evidence, withdrawal and scheduling."""
from copy import deepcopy
from datetime import date,timedelta
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from . import formula as f, lab, review, genetics, evaluate, schedule


def candidate(n):
    return dict(expr=['max',list(f.TERMS)[n],'isolation'],scope='trend',curve='sqrt')


def metrics():
    return {k:dict(cagr=.34,mdd=.17) for k in evaluate.CASES+('dev','validation')}


class ProgramTests(TestCase):
    def test_language(self):
        x=candidate(0)
        self.assertEqual(f.identity(x),f.identity(dict(x,expr=['max','isolation','weak5'])))
        tree='weak5'
        for i in range(8):
            tree=['max',tree,'weak20']
        for payload in (['__import__','weak5','weak20'],['max','close_tomorrow','heat'],tree,
                        ['mul','weak5','weak5'],{},['min',True,3],['min','volume','../etc']):
            with self.assertRaises(ValueError):
                f.factory(dict(x,expr=payload))
        with self.assertRaises(ValueError):
            f.factory(dict(x,fee=0))
        self.assertFalse(genetics.possible(['mul','thin','volume']))

    def test_worker_denies_side_effects(self):
        source='''from rsi2.evaluate import isolate
import socket,subprocess
isolate()
for attempt in (lambda: socket.socket(),lambda: open('/dev/null','w'),lambda: subprocess.Popen(['true'])):
    try:
        attempt()
    except PermissionError:
        continue
    raise RuntimeError('unexpectedly allowed')
'''
        subprocess.run([sys.executable,'-B','-c',source],check=True,timeout=20)

    def test_evolution(self):
        xs,_,_=genetics.propose([],{},'a','2026-12-31',1)
        self.assertEqual(len(xs),8)
        records=[dict(x,status='储备',score=.01) for x in xs]
        kids,w,ops=genetics.propose(records,{},'b','2027-01-28',2)
        self.assertTrue({'变异','交叉'}<={r['mode'] for r in kids})
        self.assertFalse({r['id'] for r in xs}&{r['id'] for r in kids})
        self.assertAlmostEqual(sum(w.values()),1)
        self.assertAlmostEqual(sum(ops.values()),1)
        records[0]['feedback']=-.9
        self.assertLess(genetics.learn(records)[0]['trend'],w['trend'])
        self.assertTrue(all(k['parents'] for k in kids if k['mode']!='发明'))

    def test_no_future_access(self):
        class History:
            def value(self,i,c,key):
                self_check.assertEqual(i,7)
                return .02
            def score(self,i,c):
                self_check.assertEqual(i,7)
                return 0
            days={7:dict(valid=True,domestic=7,weak=4,rising=2,leaders='')}
        self_check=self
        for term in f.TERMS:
            self.assertTrue(0<=f.evaluate([term],History(),7,'510300')<=3)


class ReviewTests(TestCase):
    def test_admission(self):
        state=dict(records=[],generation=0,rounds=[],actions=[],engine=f.engine_id())
        items,weights,ops=genetics.propose([],{},'trial','2026-12-31',1)
        plan=lab.seal(dict(generation=1,candidates=items,round='2026-12',weights=weights,operations=ops))
        baseline=dict(metrics=metrics(),trace='same')
        results={}
        for i,x in enumerate(items):
            new=metrics()
            new['close1']['cagr']+=.001
            new['dev']['cagr']+=.001*i
            results[x['id']]=dict(metrics=new,trace=str(i),changes=11)
        report=lab.seal(dict(plan=plan['checksum'],through='2026-12-30',baseline=baseline,results=results))
        rows=lab.qualify(state,plan,report,'2026-12-31')
        self.assertEqual(sum(x['status']=='旁路观察' for x in rows),2)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            ids=lab.project(state,'2026-12-31',root)
            self.assertEqual(len(ids),2)
            self.assertEqual(lab.load(root)['generation'],1)
            before=lab.read(root/'active.json')
            self.assertEqual(ids,lab.project(state,'2026-12-31',root))
            self.assertEqual(before,lab.read(root/'active.json'))
            with patch.object(review.lane,'run'):
                review.review(root,stop=ids[0])
            self.assertEqual([x['id'] for x in lab.read(root/'active.json')['items']],[ids[1]])
            self.assertEqual(len(lab.load(root)['records']),8)
            with self.assertRaises(ValueError):
                review.review(root,stop=ids[0])

    def test_summary_cannot_improve_admission(self):
        x=dict(metrics=metrics(),changes=12,trace='new')
        ref=dict(metrics=metrics(),trace='ref')
        x['metrics']['recent']=dict(total=999.)
        self.assertTrue(evaluate.grade(x,ref)[1])
        x['metrics']['open11']['cagr']+=.01
        self.assertFalse(evaluate.grade(x,ref)[1])
        x['metrics']['cash11']['mdd']+=.04
        self.assertTrue(evaluate.grade(x,ref)[1])

    def test_review_waits_then_retires(self):
        def sequence(rate,weight):
            return [dict(date=(date(2027,1,4)+timedelta(days=i)).isoformat(),
                         target='510300',risk_weight=weight,ret=rate) for i in range(60)]
        a,b=sequence(-.001,.4),sequence(.001,.7)
        self.assertFalse(review.outcome(a,b)['passed'])
        self.assertTrue(review.outcome(b,a)['passed'])
        self.assertIsNone(review.outcome(b,b)['reward'])
        row=dict(id='test',name='test',spec=candidate(1),born='2026-12-31',status='旁路观察')
        book=dict(date=a[-1]['date'],candidate=dict(events=a[:59]),baseline=dict(events=b[:59]))
        with patch.object(review.lane,'validate'):
            self.assertEqual(review.review_one(row,book,book['date']),[])
            book['candidate']['events']=a
            book['baseline']['events']=b
            self.assertEqual(len(review.review_one(row,book,book['date'])),1)
            self.assertEqual(row['status'],'暂停')
            self.assertEqual(review.review_one(row,book,book['date']),[])

    def test_deny_bad_checksums(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'state.json'
            path.write_text('{"schema":1}')
            with self.assertRaises(ValueError):
                lab.load(path.parent)

    def test_cron_is_reversible(self):
        existing=b'0 17 * * * old\n'
        result=schedule.edit(existing,False)
        self.assertEqual(result,schedule.edit(result,False))
        self.assertEqual(schedule.edit(result,True),existing)
        self.assertFalse(any(x in result for x in (b'push_signal',b'daily_job',b'record.py')))


class ResizeTests(TestCase):
    def test_no_trade_on_missing_resize(self):
        from research.dynamic_20261216.engine import Step
        class Prices:
            def price(self,i,c):
                if c=='510300':
                    return [10.,float('nan'),11.][i]
                return 1.
        class M:
            def marks(self,clock):
                return (Prices(),)*3
        seq=[Step(i,str(i),str(i),None if i==0 else '510300','510300','510300',
                  (weight,),dict(reason='trend'),i==0,False,'trial',0)
             for i,weight in enumerate([1.,.4,1.])]
        x=evaluate.settle(M(),seq,'lag')
        self.assertEqual(x[1]['risk'],1.)
        self.assertEqual(x[1]['turnover'],0.)
        self.assertTrue(x[1]['untradable'])
        self.assertAlmostEqual(x[2]['gross'],.1)
        self.assertEqual(seq[1].weights,(.4,))
