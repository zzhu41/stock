"""Offline timing, integrity and idempotence tests for the quote recorder."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from rsi_lab import quotes as q


def raw(t):
    return {code: dict(name='unused', price=1.5, open=1.4, prev_close=1.3, volume=123,
                       date=t.date().isoformat(), timestamp=t.strftime('%Y-%m-%d %H:%M:%S'))
            for code in q.ASSETS}


class TestQuotes(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 12, 31, 14, 50, 2)
        self.fetch = Mock(return_value=raw(self.now-timedelta(seconds=4)))

    def record(self, slot=None, **kwargs):
        defaults = dict(clock=lambda: self.now, fetch=self.fetch, root=self.root)
        return q.collect(slot, **dict(defaults, **kwargs))

    def test_intra_minimal_and_idempotent(self):
        for minute in (50, 51, 55):
            self.now = self.now.replace(minute=minute)
            self.fetch.return_value = raw(self.now-timedelta(seconds=4))
            self.assertEqual(self.record()['status'], 'saved')
            path = self.root/'2026-12-31'/('14%d.json' % minute)
            before = path.read_bytes()
            data = json.loads(before)
            self.assertEqual(len(data['quotes']),11)
            self.assertNotIn('name', data['quotes']['510300'])
            self.assertEqual(self.record('14:%d' % minute)['status'], 'exists')
            self.assertEqual(path.read_bytes(),before)
            self.fetch.assert_called_once_with(q.ASSETS, detailed=True)
            self.fetch.reset_mock()

    def test_no_backdating(self):
        for slot in ('15:05', '14:51', q.LATE):
            with self.assertRaises(ValueError):
                self.record(slot)
        self.now = self.now.replace(hour=16)
        with self.assertRaises(ValueError):
            self.record()
        self.fetch.assert_not_called()

    def test_calendar(self):
        self.now = self.now.replace(month=10, day=1)
        self.assertEqual(self.record()['status'], 'closed')
        self.fetch.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])
        self.now = self.now.replace(year=2027, month=1, day=4)
        with self.assertRaises(ValueError):
            self.record(calendar=lambda day: None)
        self.fetch.return_value = raw(self.now)
        self.assertEqual(self.record(calendar=lambda day: None)['calendar'], 'unknown')

    def test_reject_incomplete_or_invalid(self):
        for key,value in [('price',0), ('price',float('nan')), ('open', None), ('prev_close',-1),
                          ('volume',0), ('volume',float('inf')), ('volume',True),
                          ('date','2026-12-30'), ('timestamp','2026-12-30 14:50:02'),
                          ('timestamp','2026-12-31 14:50:03'), ('timestamp','2026-12-31 14:49:31')]:
            self.fetch.return_value = raw(self.now)
            self.fetch.return_value['511880'][key] = value
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                self.record()
        self.fetch.return_value.pop('511880')
        with self.assertRaises(ValueError):
            self.record()
        self.assertEqual(list(self.root.rglob('*.json')), [])

    def test_late_result_not_published(self):
        for schedule in ([self.now,self.now+timedelta(minutes=1)],
                         [self.now,self.now,self.now+timedelta(minutes=1)],
                         [self.now,self.now+timedelta(days=1)]):
            with self.assertRaises(ValueError):
                self.record(clock=Mock(side_effect=schedule))
        self.assertTrue(all(f.suffix=='.lock' for f in self.root.rglob('*') if f.is_file()))

    def test_close_and_late_separate(self):
        self.now = self.now.replace(hour=15, minute=5)
        self.fetch.return_value = raw(self.now.replace(hour=14,minute=59))
        with self.assertRaises(ValueError):
            self.record()
        self.fetch.return_value = raw(self.now.replace(minute=0))
        self.assertEqual(self.record()['kind'],'close_proxy')
        self.now = self.now.replace(hour=17, minute=0)
        self.fetch.return_value = raw(self.now.replace(hour=16, minute=14))
        self.assertEqual(self.record(q.LATE)['status'],'saved')
        folder = self.root/'2026-12-31'
        self.assertTrue(json.loads((folder/'1505.json').read_text())['scheduled'])
        self.assertFalse(json.loads((folder/'late_close.json').read_text())['scheduled'])

    def test_preserve_corrupt_file(self):
        folder = self.root/'2026-12-31'
        folder.mkdir()
        path = folder/'1450.json'
        path.write_text('corrupt')
        with self.assertRaises(ValueError):
            self.record()
        self.fetch.assert_not_called()
        self.assertEqual(path.read_text(),'corrupt')
