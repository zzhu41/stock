"""No network or live database writes."""
from datetime import date,datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import unittest
import zipfile
from unittest.mock import patch
from . import breadth, history, quotes, risk, storage, szse

DAY='2026-12-31'


def series(n, end='2026-12-30'):
    day=date.fromisoformat(end)
    return [[(day-timedelta(days=n-i-1)).isoformat(),10.,10.,10.,10.,100.] for i in range(n)]


def quote(price=11.,prev=10.):
    return dict(stamp=DAY+' 15:00:00',price=price,prev=prev,open=prev,high=max(price,prev),
                low=min(price,prev),volume=200.,amount=1200.,hi=11.,lo=9.)


class TestBreadth(unittest.TestCase):
    def setUp(self):
        self.root=TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.directory=Path(self.root.name)

    def test_market_counts_and_limits(self):
        q={'a':quote(),'b':quote(9.),'c':quote(10.)}
        q['b']['hi']=q['b']['lo']=None
        a=breadth.summary('abcd',q,DAY)
        self.assertEqual([a[k] for k in ('total','quoted','up','down','flat','limit_eligible','limit_up','limit_down')],
                         [4,3,1,1,1,2,1,0])

    def test_missing_and_short_history(self):
        with storage.database(self.directory) as db:
            storage.save_bars(db,'a',series(499))
            storage.save_bars(db,'b',series(19))
            storage.save_bars(db,'c',series(500))
            b,h=breadth.calculate(db,DAY,'intraday',list('abcd'),{'a':quote(),'b':quote(9.),'d':quote()})
            self.assertEqual(b['ma500'],dict(above=1,eligible=1,ratio=1.))
            self.assertEqual(b['ma20'],dict(above=1,eligible=2,ratio=.5))
            self.assertEqual(b['ma60']['eligible'],1)
            self.assertEqual(b['rebase_pending'],1)
            self.assertEqual(h[-1]['date'],DAY)
            self.assertEqual(db.execute("SELECT MAX(end) FROM bars").fetchone()[0],'2026-12-30')

    def test_do_not_mix_adjustment(self):
        with storage.database(self.directory) as db:
            storage.save_bars(db,'a',series(61))
            b,_=breadth.calculate(db,DAY,'close',['a'],{'a':quote(prev=9.9)})
            self.assertIsNone(b['ma20']['ratio'])
            self.assertEqual(b['rebase_pending'],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pending").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT end FROM bars").fetchone()[0],'2026-12-30')

    def test_close_increment_idempotent(self):
        with storage.database(self.directory) as db:
            storage.save_bars(db,'a',series(19))
            a,_=breadth.calculate(db,DAY,'close',['a'],{'a':quote()})
            b,_=breadth.calculate(db,DAY,'close',['a'],{'a':quote()})
            self.assertEqual(a['ma20'],b['ma20'])
            self.assertEqual(db.execute("SELECT n FROM bars").fetchone()[0],20)

    def test_factor_as_of(self):
        bars=[dict(day=d,open=price,close=price,high=price,low=price,volume=100)
              for d,price in [('2026-12-29',20),('2026-12-30',10)]]
        rows,basis=history.sina_adjust(bars,[{'d':'2026-12-30','f':'1'},{'d':'2026-01-01','f':'2'}],'sh600000',DAY)
        self.assertEqual(rows[0][2],rows[1][2])
        self.assertEqual(rows[0][-1],1.)
        self.assertEqual(basis,'sina_qfq')
        with self.assertRaises(ValueError):
            history.sina_adjust(bars,[{'d':'2026-01-01','f':'2'}],'sh600000',DAY)

    def test_future_or_duplicate_bars(self):
        for bars in (series(2,'2027-01-04'),series(1)*2):
            with self.assertRaises(ValueError):
                history.parse_bars(dict(data={'a':dict(day=bars)}),'a',DAY)

    def test_weekend_and_holiday(self):
        self.assertTrue(breadth.fresh('2027-01-04',series(1,DAY)[0],10.))
        self.assertFalse(breadth.fresh('2027-01-05',series(1,DAY)[0],10.))


class TestQuote(unittest.TestCase):
    def sample(self):
        f=['']*88
        for k,x in {2:'513100',3:2.181,4:2.207,5:2.188,6:1170690,9:2.181,10:2631,
                    19:2.182,20:3732,30:'20261231161446',33:2.191,34:2.178,35:'2.181/1170690/255568095',
                    44:211.22,47:2.428,48:1.986,72:9684610600,77:18.67,78:1.8379}.items():
            f[k]=str(x)
        return f

    def test_reference_and_spread(self):
        f=self.sample()
        q=quotes.etf(f,quotes.quote(f,DAY,'close'))
        self.assertAlmostEqual(q['iopv_premium'],2.181/1.8379-1)
        self.assertFalse(q['iopv_trusted'])
        self.assertEqual(q['shares'],9684610600)
        self.assertEqual(q['turnover_cny'],255568095)
        self.assertAlmostEqual(q['spread_bp'],10/2.1815)

    def test_incorrect_iopv_and_qty(self):
        f=self.sample()
        f[78]='1.70'
        f[72]='12'
        q=quotes.etf(f,quotes.quote(f,DAY,'close'))
        self.assertIsNone(q['iopv'])
        self.assertIsNone(q['shares'])

    def test_quote_date_and_clock(self):
        f=self.sample()
        self.assertIsNone(quotes.quote(f,'2026-12-30','close'))
        f[30]='20261231144659'
        self.assertIsNone(quotes.quote(f,DAY,'close'))
        with patch.object(quotes,'now',return_value=datetime(2026,12,31,14,46,59)):
            self.assertIsNotNone(quotes.quote(f,DAY,'intraday'))
        with patch.object(quotes,'now',return_value=datetime(2026,12,31,14,50,59)):
            self.assertIsNone(quotes.quote(f,DAY,'intraday'))

    def test_references_cutoff(self):
        x=risk.values([['2026/12/31','1'],['2026/12/30','NaN'],['2027/01/01','2'],['','']],
                      '%Y/%m/%d',DAY)
        self.assertEqual(x,{DAY:1.})

    def test_dated_shenzhen(self):
        data=io.BytesIO()
        def r(values):
            return '<row>'+''.join('<c r="%s1"><is><t>%s</t></is></c>'%(k,v)
                                    for k,v in zip('ABCD',values))+'</row>'
        with zipfile.ZipFile(data,'w') as book:
            body=r(['日期','基金代码','基金简称','基金规模(份)'])+r([DAY,'159915','test','12,345'])
            book.writestr('xl/worksheets/sheet1.xml','<sheetData xmlns="%s">%s</sheetData>'%(szse.NS[1:-1],body))
        self.assertEqual(szse.parse(data.getvalue(),DAY,DAY),{DAY:12345})


class TestReconstruction(unittest.TestCase):
    def test_reconstructed_sample_and_no_lookahead(self):
        from .reconstruct import reconstruct
        import json
        with TemporaryDirectory() as tmp,storage.database(Path(tmp)) as db:
            db.execute("INSERT INTO membership VALUES(?,?,?)",(DAY,DAY,storage.dump(['a','b'])))
            stock=series(500,DAY)
            stock[-1][2]=12.
            storage.save_bars(db,'a',stock)
            storage.save_bars(db,'b',series(20,DAY))
            self.assertEqual(reconstruct(db,DAY),500)
            value=db.execute('SELECT body FROM aggregate_history WHERE day=?',(DAY,)).fetchone()[0]
            result=json.loads(value)
            self.assertEqual(result['ma500'],dict(above=1,eligible=1,ratio=1.))
            self.assertEqual(result['ma20'],dict(above=1,eligible=2,ratio=.5))
            storage.save_bars(db,'a',series(500,'2027-01-04'))
            with self.assertRaises(ValueError):
                reconstruct(db,DAY)

    def test_early_or_damaged_availability(self):
        with TemporaryDirectory() as tmp,storage.database(Path(tmp)) as db:
            risk.save(db,'qvix',{'2026-11-18':14.8,'2027-01-05':29.0},'test')
            risk.save(db,'usdcny',{DAY:6.7},'test')
            issues=[]
            with patch.object(risk,'get',side_effect=OSError):
                values=risk.references(db,DAY,'close',{}, {},issues)
            self.assertEqual(values['qvix']['date'],'2026-11-18')
            self.assertIsNone(values['qvix']['value'])
            self.assertTrue(values['qvix']['stale'])

    def test_wrong_day_quote_not_added(self):
        with TemporaryDirectory() as tmp,storage.database(Path(tmp)) as db:
            storage.save_bars(db,'a',series(60,DAY))
            stats,_=breadth.calculate(db,DAY,'close',['a'],{'a':quote(11.)})
            self.assertEqual(stats['rebase_pending'],1)
            self.assertIsNone(stats['ma60']['ratio'])
