from .study import Spec,replace,market,run,CONFIG
from .second import TRIPLE

THIRD = dict(R2=Spec('base'),triple=TRIPLE)
for gate in ('base','strict','below','loss','shock'):
    simple = replace(TRIPLE,gate=gate)
    if gate!='base':
        THIRD[gate+'_triple'] = simple
    for trigger in ('all','bear','weak','cross'):
        THIRD[gate+'_'+trigger] = replace(simple,volatility=trigger,hot=True)

if __name__=='__main__':
    CONFIG.update(THIRD)
    run(market(),THIRD,'third_')
