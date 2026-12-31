"""Local read-only deployment audit. No HTTP, pushes, or shadow settlement."""
import json
from pathlib import Path
from dashboard.replay import replay
from dashboard.desk import snapshot
from rsi_lab.deploy import block
from rsi_lab.schedule import read, block as original
from rsi_lab.ops import ROOT
from v14.ledger import release
from v14.runtime import public_view


def verify():
    curves=json.loads((ROOT/'metrics.json').read_text())
    checked=0
    for row in curves:
        if row['period']!='frozen':
            continue
        stats=replay(dict(model=[row['model']],compare=['none'],clock=[row['clock']],
                          bp=[str(row['bp'])]))['main']['metrics']
        for k in ('cagr','days','total'):
            assert abs(stats[k]-row[k])<1e-10
        # UI shows signed declines; the research table reports magnitudes.
        assert abs(stats['mdd']+row['mdd'])<1e-10
        checked+=1
    assert checked==36
    crons=read()
    assert crons.count(block())==1 and crons.count(original().encode())==1
    assert public_view()['release']==release()
    view=snapshot()
    assert not view['missing'] and len(view['strategy']['accounts'])==5
    print('matched curves:',checked,'accounts:',len(view['strategy']['accounts']),
          'status:',view['strategy']['mode'],'scheduled jobs verified')


if __name__=='__main__':
    verify()
