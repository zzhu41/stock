from unittest import TestCase
from unittest.mock import patch
import numpy as np
from .study import signal,Spec,OUT,market,cash,e,Guard,CONFIG
from .fourth import FOURTH


class TestGuard(TestCase):
    def test_veto(self):
        x = dict(valid=True,leaders='',bench_ma180=-1,weak=4,rising=2,domestic=7,shock=False)
        self.assertEqual(signal(Spec('strict'),x),(True,False))
        self.assertEqual(signal(Spec('shock'),x),(False,True))
        self.assertEqual(signal(Spec('shock'),dict(x,shock=True)),(True,False))

    def test_reference(self):
        with np.load(OUT/'paths.npz') as z:
            for mode in ('quick','prior'):
                self.assertEqual(z['history_close_'+mode+'_pos'][:3097].tolist().count('CNY'),191)
        with np.load(OUT/'fourth_paths.npz') as z:
            for mode in FOURTH:
                for clock in e.CLOCKS:
                    k = 'history_'+clock+'_'+mode
                    exposure = z[k+'_risk']
                    self.assertTrue(((exposure>=-1e-12)&(exposure<=1+1e-12)).all())
                    self.assertTrue((exposure[z[k+'_pos']=='CNY']==0.).all())

    def test_prefix(self):
        m = market()
        with np.load(OUT/'fourth_paths.npz') as z:
            with patch.dict(CONFIG,FOURTH):
                for name in ('R2','base_sqrt','shock_sqrt','strict_sqrt'):
                    steps = e.decisions(m,'open',name,cash.START,'2026-11-30',factory=Guard)
                    self.assertTrue(all(not s.signal or s.signal<s.date for s in steps))
                    out = cash.execute(m,steps,'open')
                    np.testing.assert_allclose([x['gross'] for x in out],z['post_open_'+name+'_gross'][:len(out)],atol=1e-13,rtol=0)
