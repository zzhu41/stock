"""The same market-to-weight model is used by historical and live simulations.

V14 adds dynamic dip sizing to shock_sqrt. Forward-only valuation restrictions
are applied in the ledger, never by injecting today's valuation into history.
"""
from research.adaptive_20261231.model import Model, Rule
from research.guard_20261231.study import Guard, Spec


SPECS = {
    'R2': Spec('base'),
    'base_sqrt': Spec('base', hot=True, triple=True, volatility='sqrt'),
    'shock_sqrt': Spec('shock', hot=True, triple=True, volatility='sqrt'),
    'strict_sqrt': Spec('strict', hot=True, triple=True, volatility='sqrt'),
    'v14': Spec('shock', hot=True, triple=True, volatility='sqrt', size=True),
}


class Strategy(Guard):
    """Adapter for engine.decisions(m, clock, 'v14', start, factory=Strategy)."""
    def __init__(self, data, cfg, kind, scale=1.):
        if scale != 1.:
            raise ValueError("unsupported live parameter override")
        Model.__init__(self, data, cfg, 'size_weak')
        self.kind = kind
        self.spec = SPECS[kind]
        self.rule = Rule(size=self.spec.size)
        self.off = self.pending = False
