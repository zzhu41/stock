from .study import Spec,replace,market,run,CONFIG

TRIPLE = Spec('base',triple=True)
SECOND = dict(R2=Spec('base'), triple=TRIPLE, handoff=Spec('base',handoff=True),
              pair=replace(TRIPLE,handoff=True), pair_heat=replace(TRIPLE,handoff=True,hot=True))
for gate in ('strict','sync','pressure','unanimous'):
    combo = replace(TRIPLE,gate=gate,handoff=True)
    SECOND[gate+'_triple'] = replace(TRIPLE,gate=gate)
    SECOND[gate+'_pair'] = combo
    SECOND[gate+'_hot'] = replace(combo,hot=True)
    SECOND[gate+'_trial'] = replace(combo,size=True)

if __name__=='__main__':
    CONFIG.update(SECOND)
    run(market(),SECOND,'second_')
