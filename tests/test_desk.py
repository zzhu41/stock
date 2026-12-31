"""Browser board regressions: no network, credentials, personal ledger, or broker."""
from pathlib import Path
import json
import subprocess
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dashboard.desk import project_market, project_strategy, research, snapshot
from dashboard.replay import replay
import web_app

ROOT = Path(__file__).resolve().parents[1]


class Replay(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'backtest.json'
        self.day='2026-09-24'
        self.sample=dict(dates=['2026-09-22','2026-09-23',self.day],
             models={m:{c:dict(position=['513100','CNY','511880'], risk=[1.,0.,0.],
                              turnover=[1.,1.,1.],gross=[0.,g,0.])
                        for c,g in [('close',-.02),('open',.03),('lag',.04)]}
                         for m in ('V14','V14_cash','R2')})
        self.path.write_text(json.dumps(self.sample))

    def query(self,**params):
        return replay({k:[v] for k,v in params.items()},self.path)

    def test_default_is_restricted_scenario(self):
        main=self.query()['main']
        self.assertEqual(main['model'],'V14_cash')
        self.assertEqual(main['curve'][0][1],1.)
        self.assertEqual(main['metrics']['cash'],1)
        self.assertEqual(main['curve'][2][3],'511880')
        self.assertIsNone(main['metrics']['cagr'])

    def test_slice_includes_first_selected_return_and_fees(self):
        m=self.query(start='2026-09-23',end='2026-09-23',bp='11')
        self.assertEqual(len(m['main']['curve']),1)
        self.assertAlmostEqual(m['main']['metrics']['total'], .98*(1-.0011)-1)
        self.assertAlmostEqual(m['main']['metrics']['mdd'],m['main']['metrics']['total'])
        self.assertEqual(m['compare']['metrics'],m['main']['metrics'])

    def test_switch_clock(self):
        m=self.query(clock='open',bp='0',compare='none')
        self.assertAlmostEqual(m['main']['metrics']['total'],.03)
        self.assertIsNone(m['compare'])

    def test_invalid(self):
        for k,v in [('bp','nan'),('bp','-1'),('bp','101'),('clock','unknown'),('model','../'),
                    ('start','2027-02-29'),('end','2011-01-01')]:
            with self.assertRaises(ValueError):
                self.query(**{k:v})

    def test_does_not_substitute_core_for_pressure(self):
        del self.sample['models']['V14_cash']
        self.path.write_text(json.dumps(self.sample))
        with self.assertRaises(KeyError):
            self.query()


class Projections(unittest.TestCase):
    def test_preview_omits_nav_and_internal_fields(self):
        obj=project_strategy(dict(mode='preview',signal_id='secret',accounts={
            'v14':dict(weights={'CNY':1},target='CNY',events=[{}],nav=2.1,secret='private',token=1),
            'real':dict(holding='513100')}))
        self.assertEqual(set(obj['accounts']),{'v14'})
        v=obj['accounts']['v14']
        self.assertNotIn('nav',v)
        self.assertEqual(v['events'],[])
        self.assertNotIn('secret',json.dumps(obj))

    def test_no_pass_through(self):
        fake=dict(secret='never',issues=['https://example.test/private','unknown'],health={'password':'never'},
                  breadth=dict(quoted=12,total=13,cached=6,ma20=dict(above=3,eligible=5,ratio=.6)),
                  risk=dict(qvix=dict(stale=True,value=None)),etf={'518880':{'key':'never','price':9}})
        h=project_market(fake)
        self.assertEqual(h['issues'],['unknown'])
        self.assertEqual(h['breadth']['ma20']['eligible'],5)
        self.assertIsNone(h['risk']['qvix']['value'])
        self.assertNotIn('never',json.dumps([h,research(fake)]))

    def test_failed_provider_keeps_others(self):
        with patch('dashboard.desk.strategy',side_effect=Exception('secret')),patch('dashboard.desk.load',return_value={}), \
                patch('dashboard.desk.indicators',return_value={'date':'2026-09-24'}):
            d=snapshot()
        self.assertIn('strategy',d['missing'])
        self.assertNotIn('secret',json.dumps(d))
        self.assertEqual(d['indicators']['date'],'2026-09-24')


class Boundaries(unittest.TestCase):
    def check(self,ip,headers,token=''):
        req=SimpleNamespace(client_address=(ip,1234),headers=headers)
        with patch.object(web_app,'RECORD_TOKEN',token):
            return web_app.Handler._private(req)

    def test_remote_read_or_write_requires_token(self):
        self.assertFalse(self.check('203.0.113.1',{'Host':'localhost'}))
        self.assertFalse(self.check('203.0.113.1',{},'ok'))
        self.assertTrue(self.check('203.0.113.1',{'X-Token':'ok'},'ok'))

    def test_local_requires_direct_request(self):
        self.assertTrue(self.check('127.0.0.1',{'Host':'localhost:8081'}))
        for hdrs in [{'Host':'foo.example'}, {'Host':'localhost','Origin':'https://foo.example'},
                     {'Host':'127.0.0.1','X-Forwarded-For':'x'}]:
            self.assertFalse(self.check('127.0.0.1',hdrs))

    @unittest.skipUnless(shutil.which('node'),'needs node')
    def test_script_and_ledger_gate(self):
        subprocess.run(['node','--check',str(ROOT/'web/desk.js')],check=True)
        html=(ROOT/'web/index.html').read_text()
        self.assertNotIn('localStorage',html)
        self.assertNotIn('不与上方历史回测净值拼接',html)
        self.assertNotIn('loadLedger(',html.split('async function loadSeries()')[1].split('let authToken')[0])
