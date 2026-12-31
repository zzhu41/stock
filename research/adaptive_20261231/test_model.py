import unittest
from pathlib import Path
import csv

import numpy as np
from research.adaptive_20261231.model import own,initial,dip_weight,top_weight,context,JOINT


class TestAdaptive(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(510300)
        self.p = np.exp(np.cumsum(rng.normal(0,.01,810)))
        self.v = rng.lognormal(5,1,len(self.p))

    def test_prefix(self):
        values = own(self.p,self.v)
        for length in (270,499,500,608,785):
            partial = own(self.p[:length],self.v[:length])
            for key in values:
                np.testing.assert_array_equal(partial[key],values[key][:length])

    def test_units(self):
        a,b = own(self.p,self.v),own(11*self.p,31*self.v)
        for k in a:
            np.testing.assert_allclose(a[k],b[k],atol=1e-11,rtol=0)

    def test_shock_reference(self):
        p,v = self.p.copy(),self.v.copy()
        p[-5:] *= .6
        v[-1] *= 1000
        a,b = own(self.p,self.v),own(p,v)
        for k in ('risk5','vol_fence'):
            self.assertEqual(a[k][-1],b[k][-1])
        self.assertGreater(b['shock'][-1],a['shock'][-1])

    def test_ma_warmup(self):
        a = own(self.p,self.v)
        self.assertTrue(np.isnan(a['z500'][498]))
        self.assertTrue(np.isfinite(a['z500'][499]))
        class D:
            def value(self,t,c,k):
                return 1. if k=='volume_ratio' else a[k][t]
        result = context(D(),450,'x',JOINT)
        self.assertFalse(result['has_slow'])
        self.assertEqual(result['long_z'],a['z250'][450])

    def test_weight(self):
        self.assertLess(initial(-.1),initial(-1))
        self.assertLess(initial(-2),1)
        self.assertLess(dip_weight(.4,.1,0,0,False),dip_weight(.4,.8,0,0,False))
        self.assertLess(dip_weight(.7,1,0,2,True),dip_weight(.7,1,0,2,False))
        self.assertLess(dip_weight(.6,1,2,0,False),1)
        self.assertEqual(top_weight(3,2,False),1)
        self.assertLess(top_weight(3,2,True),top_weight(2,2,True))

    def test_repeated_runs(self):
        def read(filename):
            with (Path(__file__).parent/filename).open() as fp:
                return {(r['model'],r['period'],r['clock'],r['bp']):r
                        for r in csv.DictReader(fp) if r['model'] in ('R2','size')}
        a,b = read('summary.csv'),read('followup.csv')
        self.assertEqual(len(a),72)
        self.assertEqual(set(a),set(b))
        for k in a:
            for key in ('total','mdd','exposure'):
                self.assertEqual(a[k][key],b[k][key])

    def test_execution(self):
        with (Path(__file__).parent/'weights.csv').open() as fp:
            for x in csv.DictReader(fp):
                self.assertTrue(0<=float(x['weight'])<=1)
                if x['clock']!='close' and x['signal']:
                    self.assertLess(x['signal'],x['date'])

    def test_same_target_overlay(self):
        with (Path(__file__).parent/'weights.csv').open() as fp:
            obs = {(r['model'],r['clock'],r['date']):r for r in csv.DictReader(fp)}
        for (model,clock,date),row in obs.items():
            if model=='size_weak':
                self.assertEqual(obs['R2',clock,date]['holding'],row['holding'])

    def test_control_consistency(self):
        def rows(name):
            with (Path(__file__).parent/name).open() as fp:
                return [r for r in csv.DictReader(fp) if r['model']=='size_weak']
        a,b=rows('followup.csv'),rows('controls.csv')
        self.assertEqual(len(a),36)
        self.assertEqual(a,b)
