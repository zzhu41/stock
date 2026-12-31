"""Local synthetic fixtures only. No production account or market files required."""
from datetime import datetime,timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import capture as c


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-31"
        self.prior = "2026-12-30"
        self.now = datetime(2026,12,31,15,0,tzinfo=c.store.TZ)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.path = self.dir/(self.day+".json")
        code = c.ASSETS[0]
        self.seed = dict(manifest_hash="test",tr={x:[] for x in c.ASSETS})
        history = [(self.now.date()-timedelta(days=500-i),1,1,2) for i in range(500)]
        rows = [(d.isoformat(),x,y,z) for d,x,y,z in history]
        self.state = dict(last_completed=self.prior,seed_manifest_sha256="test",
                          assets={x:dict(tr=rows) for x in c.ASSETS},
                          calendar=["2026-12-28","2026-12-29",self.prior])
        self.quote = self.day+" 14:49:59"
        self.meta = dict(signal_date=self.day,provisional_date=self.day,completed_through=self.prior,
                         seed_manifest_sha256="test", quote_timestamps={x:self.quote for x in c.ASSETS},
                         receipts={x:dict(raw_quote_info=dict(date=self.day,open=2),
                                          source_urls={"raw":"DO-NOT-COPY"}) for x in c.ASSETS})
        features = dict.fromkeys(c.FIELDS,0.)
        features.update(bars=501,close=1.1,ret1=.1,volume_ratio=2.,free_text="DO-NOT-COPY")
        self.diag = dict(bull=True,indicators={x:features.copy() for x in c.ASSETS},
                         prior_quote_dates={x:self.prior for x in c.ASSETS})
        decision = dict(c.IDENTITY,signal_date=self.day,target=code,executable=True,
                        panic=False,crash=False,lock_active=False,previous_holding=code,
                        diagnostics=self.diag)
        self.a = dict(c.IDENTITY,version=1,last_date=self.day,start_date="2026-12-28",
                      nav=2.,units=1.,mark_raw_price=2.,peak_nav=2.,holding=code,
                      quote_timestamp=self.quote,quote_volume=4.,last_decision=decision,
                      data_metadata=self.meta,events=[dict(date=d) for d in
                      ("2026-12-28",self.prior,self.day)])
        self.j = dict(date=self.day,primary_version=c.store.PRIMARY_VERSION,
                      target=code,account_states={c.store.PRIMARY_ACCOUNT:self.a},
                      updated_accounts=[c.store.PRIMARY_ACCOUNT],signal_id="dummy",
                      committed_at=self.day+"T14:50:10",text=(
                          "DO-NOT-COPY\n 513100 纳指ETF 溢价 +10.00% (现价 1.1 / 净值 1.0@2026-12-30)"))

    def build(self):
        return c.build(self.j,self.day,self.now,self.seed,self.state)

    def test_values_and_minimization(self):
        obj = self.build()
        self.assertNotIn("DO-NOT-COPY",json.dumps(obj))
        self.assertEqual(len(obj["assets"]),11)
        self.assertEqual(obj["quality"]["prior_missing_signals"],["2026-12-29"])
        self.assertEqual(obj["quality"]["raw_price_count"],1)
        row = obj["assets"]["513100"]
        self.assertIsNone(row["raw_price"])
        self.assertEqual(row["implied_seed_volume"],4.)
        self.assertAlmostEqual(row["ma500"],1.1*500/500.1-1)
        self.assertAlmostEqual(row["premium"]["spread"],.1)

    def test_future_data_rejected(self):
        self.state["last_completed"] = self.day
        with self.assertRaises(ValueError):
            self.build()

    def test_mixed_clocks_rejected(self):
        self.meta["quote_timestamps"]["513100"] = self.day+" 14:50:12"
        with self.assertRaises(ValueError):
            self.build()

    def test_wrong_account_or_version(self):
        self.a["last_decision"]["candidate_id"] = "unexpected"
        with self.assertRaises(ValueError):
            self.build()
        self.j["updated_accounts"] = []
        with self.assertRaises(ValueError):
            self.build()

    def test_incomplete_or_non_finite(self):
        self.diag["indicators"]["513100"]["mom5"] = float("nan")
        with self.assertRaises(ValueError):
            self.build()
        del self.diag["indicators"]["513100"]
        with self.assertRaises(ValueError):
            self.build()

    def test_no_backfill(self):
        with patch.object(c.store,"load_journal",return_value=self.j), patch.object(c,"market") as market:
            with self.assertRaises(ValueError):
                c.capture("2026-12-29",directory=self.dir)
            market.assert_not_called()
        self.assertEqual(list(self.dir.iterdir()),[])

    def test_immutable(self):
        payload = self.build()
        self.assertEqual(c.archive(payload,self.dir),"archived")
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        old = self.path.read_bytes()
        self.now += timedelta(minutes=1)
        self.assertEqual(c.archive(self.build(),self.dir),"unchanged")
        with self.assertRaises(ValueError):
            c.archive(dict(payload,signal_id="different"),self.dir)
        self.assertEqual(old,self.path.read_bytes())
        self.assertEqual(list(self.dir.iterdir()),[self.path])

    def test_corruption_rejected(self):
        c.archive(self.build(),self.dir)
        obj = c.verify(self.path,self.day)
        obj["model"]["virtual_nav"] = 12.
        self.path.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):
            c.verify(self.path,self.day)
        with self.assertRaises(ValueError):
            c.archive(self.build(),self.dir)
