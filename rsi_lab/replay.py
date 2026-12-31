"""Daily read-only research export. No live accounts are consumed or advanced."""
import csv
import io
import json
import numpy as np

from signal_store import ROOT, atomic_text, file_lock
from research.guard_20261231.study import END, cash, e, analysis, market
from v10_live.data import CACHE_DIR, _read_state, _load_seed
from v14.policy import SPECS,Strategy

OUT = ROOT/'data/rsi_lab'
REPORT = ROOT/'research/v14_release'
NOTES = ['同收盘由当日完整收盘信号计算，成交假设较理想。次开与次收延迟一个交易日。',
         'V14 为核心模型。V14_cash 为全程缺少可信同步估值、禁止新增跨境仓位的压力情景。均非前向业绩。',
         '现金零息，仅对实际基金交易腿收费。年度按244个交易日换算。']


class Unverified(Strategy):
    """No historical point-in-time IOPV. Refuse all new cross-border exposure."""
    def decision(self,i,state):
        action = super().decision(i,state)
        if action[0] in ('513100','513120') and action[0]!=state.holding:
            return self.single(i,state,'valuation')
        return action


def run():
    end = _read_state(CACHE_DIR/'completed.json',_load_seed())['last_completed']
    m = market(end)
    lines = []
    bundle = dict(dates=[x for x in m.dates if x>=e.START],models={},notes=NOTES)
    for kind in list(SPECS)+['V14_cash']:
        name = 'V14' if kind=='v14' else kind
        bundle['models'][name] = {}
        for clock in e.CLOCKS:
            for start in (e.START,cash.START):
                blocked = name=='V14_cash'
                steps = e.decisions(m,clock,'v14' if blocked else kind,start,
                                    factory=Unverified if blocked else Strategy)
                rows = cash.execute(m,steps,clock)
                dates = [s.date for s in steps]
                if start==e.START:
                    assert dates==bundle['dates']
                    arrays = {k:[row[k] for row in rows] for k in ('gross','turnover','position','risk')}
                    bundle['models'][name][clock] = arrays
                    spans = {'frozen':slice(0,dates.index(END)+1),'full':slice(None),
                             'dev':analysis.span(dates,2014,2023),'2024-25':analysis.span(dates,2024,2025),
                             '2026':analysis.span(dates,2026,2026)}
                    if name not in ('V14','V14_cash'):
                        with np.load(ROOT/'research/guard_20261231/fourth_paths.npz',allow_pickle=False) as old:
                            for key in ('gross','turnover','risk'):
                                prev=old['history_'+clock+'_'+name+'_'+key]
                                np.testing.assert_allclose(arrays[key][:len(prev)],prev,atol=1e-12,rtol=0)
                else:
                    spans = {'post':slice(None)}
                for bp in (1,11):
                    r = cash.returns(rows,bp)
                    for period,sl in spans.items():
                        out=rows[sl]
                        lines.append(dict(model=name,clock=clock,bp=bp,period=period,
                            start=dates[sl][0],end=dates[sl][-1],**analysis.metrics(r[sl]),
                            cash=sum(x['flat'] and x['reason']=='flat' for x in out),
                            trades=sum(x['turnover']>0 for x in out),blocks=sum(x['blocked'] for x in out),
                            exposure=float(np.mean([x['risk'] for x in out]))))
    atomic_text(OUT/'backtest.json',json.dumps(bundle,separators=(',',':'),ensure_ascii=False,allow_nan=False))
    atomic_text(OUT/'metrics.json',json.dumps(lines,ensure_ascii=False,allow_nan=False))
    return lines


if __name__=='__main__':
    import sys
    with file_lock(OUT/'backtest.lock'):
        results = run()
        if '--report' in sys.argv:
            REPORT.mkdir(exist_ok=True)
            buf=io.StringIO()
            w=csv.DictWriter(buf,list(results[0]),lineterminator='\n')
            w.writeheader()
            w.writerows(results)
            atomic_text(REPORT/'backtest.csv',buf.getvalue())
        print('backtest verified',len(results),results[-1]['end'])
