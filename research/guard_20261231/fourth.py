from .study import Spec,replace,market,run,CONFIG
from .third import THIRD

FOURTH = dict(R2=Spec('base'))
for gate in ('base','shock','strict'):
    spec = THIRD[gate+'_bear']
    FOURTH[gate+'_bear'] = spec
    FOURTH[gate+'_nohot'] = replace(spec,hot=False)
    FOURTH[gate+'_notriple'] = replace(spec,triple=False)
    FOURTH[gate+'_sqrt'] = replace(spec,volatility='sqrt')
    FOURTH[gate+'_entry'] = replace(spec,volatility='entry')

if __name__=='__main__':
    CONFIG.update(FOURTH)
    run(market(),FOURTH,'fourth_')
