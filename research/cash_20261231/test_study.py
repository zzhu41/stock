import csv
import unittest
from .study import Gate,OUT,FLAT

RED = dict(valid=True,bench_ma180=-.1,domestic=7,weak=4,rising=2,
           alternatives=3,other_weak=2,leaders='',fast_leaders='513100')


class TestGate(unittest.TestCase):
    def test_veto(self):
        self.assertTrue(Gate('quick').step(RED))
        for updates in [dict(leaders='518880'),dict(weak=3),dict(bench_ma180=.02),dict(valid=False)]:
            self.assertFalse(Gate('quick').step(dict(RED,**updates)))

    def test_sticky(self):
        g = Gate('quick')
        self.assertTrue(g.step(RED))
        self.assertTrue(g.step(dict(RED,valid=False)))
        self.assertTrue(g.step(dict(RED,weak=3)))
        self.assertFalse(g.step(dict(RED,weak=2,rising=4)))

    def test_recovery(self):
        g = Gate()
        g.step(RED)
        green = dict(RED,leaders='518880')
        self.assertTrue(g.step(green))
        self.assertFalse(g.step(green))

    def test_real_cash(self):
        with (OUT/'daily.csv').open() as fp:
            rows = [x for x in csv.DictReader(fp) if
                    (x['mode'],x['strategy'],x['clock'])==('quick','size_weak','open')]
        self.assertEqual(len(rows),62)
        self.assertEqual(sum(x['interrupted']=='True' for x in rows),1)
        for a,b in zip(rows,rows[1:]):
            self.assertLess(b['signal'],b['date'])
            if b['position']==FLAT:
                self.assertEqual(float(b['risk']),0)
                if a['position']==FLAT:
                    self.assertEqual(a['nav11'],b['nav11'])
                else:
                    self.assertAlmostEqual(float(b['turnover']),1.)
            elif a['position']==FLAT:
                self.assertAlmostEqual(float(b['turnover']),1.)
