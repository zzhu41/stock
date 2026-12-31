"""Only synthetic, signed public reports. No network, private accounts or live books."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import signal_store as store
from dashboard.rsi2 import lane, papers, report, research

ID='s2_'+'ab01'*4
DAY='2026-12-31'
PAPER='pf61bad71b024'


class RsiProjectionTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def save(self,key,payload):
        payload=dict(payload,checksum=store.record_digest(payload))
        (self.root/(key+'.json')).write_text(json.dumps(payload))

    def test_missing_checksum_and_corruption_isolation(self):
        self.save('papers',dict(status='ok',papers=[]))
        (self.root/'research.json').write_text('{"schema":1}')
        (self.root/'lane.json').write_text('{')
        obj=report(self.root)
        self.assertEqual(obj['missing'],['research','lane'])
        self.assertEqual(obj['papers']['status'],'ok')

    def test_no_untrusted_files(self):
        self.save('private',dict(mode='forward',accounts={}))
        (self.root/'lane.json').symlink_to(self.root/'private.json')
        self.assertIn('lane',report(self.root)['missing'])

    def test_candidate_whitelist_and_units(self):
        rec=dict(id=ID,name='动量候选',family='trend',status='淘汰',mode='变异',born=DAY,
                 formula='普通仓降险 · 线性 · 均值(异常放量, 五日走弱)',reason='/root/private/config',
                 spec=dict(passphrase='private'),parents=['../secret',ID],paper_ids=[PAPER,'/tmp/data'],
                 score=.41,changes=17,metrics=dict(cash11=dict(cagr=.2,mdd=.11,private=42),
                     recent=dict(total=-.053,mdd=.12,cagr=1.2)))
        self.save('research',dict(candidates=[rec,dict(rec,id='" onclick="test')],active=[ID,'private'],
                                  researcher=dict(name='种群',family_weights={'trend':.24,'private':1}),
                                  as_of=DAY,notice=['<script>','有效','https://invalid.example/']))
        data=report(self.root)['research']
        self.assertEqual(data['active'],[ID])
        c,=data['candidates']
        self.assertEqual(c['paper_ids'],[PAPER])
        self.assertEqual(c['parents'],[ID])
        self.assertEqual(c['changes'],17)
        self.assertEqual(c['method'],'变异')
        self.assertEqual(c['metrics']['cash11'],dict(cagr=.2,mdd=.11))
        self.assertEqual(c['metrics']['recent'],dict(total=-.053,mdd=.12))
        self.assertEqual(data['notice'],['有效'])
        self.assertIsNone(c['reason'])
        self.assertNotIn('private',json.dumps(data))

    def test_paper_links(self):
        def get(url):
            return papers(dict(papers=[dict(id=PAPER,title='Return reversals',year=2020,
                url=url,family='reversal',tags=['private'],raw='private')]))['papers'][0]
        for u in ('https://doi.org/10.1000/string.123-10','https://arxiv.org/abs/2002.12345',
                  'https://www.nber.org/papers/w22208'):
            self.assertEqual(get(u)['url'],u)
            self.assertNotIn('private',json.dumps(get(u)))
        for u in ('javascript:alert(1)','//doi.org/10.1234/x','https://arxiv.org.example.org/abs/1234.4321',
                  'https://doi.org@evil.test/10.2000/x','https://doi.org/10.9999/x?q=token',
                  'https://www.nber.org/papers/w123"><img src=x>', 'https://doi.org/10.1000/../token'):
            self.assertIsNone(get(u)['url'])

    def test_no_nav_in_preview_even_in_mixed_report(self):
        acct=dict(mode='preview',id=ID,date=DAY,born=DAY,nav=8.6,baseline_nav=3.2,units={'private':55},
                  events=[dict(day=DAY,nav=8.6,baseline_nav=3.2)],target='513100',risk=.25,factor=.33)
        second='s2_'+'abef'*4
        obj=lane(dict(mode='forward',accounts={ID:acct,second:dict(acct,mode='forward',id=second),
            'arbitrary':acct},errors={ID:'/tmp/private','global':'过期'}))
        self.assertEqual(obj['errors'],{'global':'过期'})
        preview,forward=obj['accounts']
        self.assertNotIn('nav',preview)
        self.assertNotIn('baseline_nav',preview)
        self.assertEqual(preview['events'],[])
        self.assertEqual(preview['factor'],.33)
        self.assertEqual(forward['events'][0]['baseline_nav'],3.2)
        self.assertNotIn('private',json.dumps(obj))

    def test_nonfinite_and_invalid_dates(self):
        obj=research(dict(as_of='2027-02-31',baseline={'open11':{'cagr':float('nan'),'mdd':False}}))
        self.assertIsNone(obj['as_of'])
        self.assertEqual(obj['baseline']['open11'],dict(cagr=None,mdd=None))
