from contextlib import closing, contextmanager
import datetime as dt
import json
import sqlite3
from pathlib import Path
import random
import re
import threading
import time
import zlib

import requests

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT/'data'/'market_hub'
TZ = dt.timezone(dt.timedelta(hours=8))
SYMBOL = re.compile(r'(?:sh|sz|bj)\d{6}')
thread = threading.local()


def now():
    return dt.datetime.now(TZ)


def get(url, *, params=None, referer="https://gu.qq.com/", tries=2, timeout=7):
    if not hasattr(thread,'client'):
        thread.client=requests.Session()
    for attempt in range(tries):
        try:
            result=thread.client.get(url,params=params,headers={
                "User-Agent":"Mozilla/5.0","Referer":referer},timeout=timeout)
            result.raise_for_status()
            return result
        except requests.RequestException as err:
            blocked = err.response is not None and err.response.status_code in (401,403,429)
            if blocked or attempt+1 == tries:
                raise
            time.sleep(.7+random.random()*.5)


@contextmanager
def database(directory=ROOT):
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    with closing(sqlite3.connect(str(directory/'market.sqlite'),timeout=12)) as db:
        db.execute("pragma journal_mode=WAL")
        db.execute("pragma synchronous=NORMAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS membership (
          day TEXT PRIMARY KEY, fetched TEXT NOT NULL, symbols BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS bars (
          symbol TEXT PRIMARY KEY, fetched TEXT NOT NULL, end TEXT NOT NULL,
          n INTEGER NOT NULL, basis TEXT NOT NULL, payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS pending (
          symbol TEXT PRIMARY KEY, since TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS quotes (
          day TEXT, slot TEXT, symbol TEXT, stamp TEXT, price REAL,
          prev REAL, open REAL, high REAL, low REAL, volume REAL, amount REAL,
          hi REAL, lo REAL, PRIMARY KEY(day,slot,symbol));
        CREATE TABLE IF NOT EXISTS series (
          series TEXT, day TEXT, value REAL, source TEXT, fetched TEXT,
          PRIMARY KEY(series,day));
        CREATE TABLE IF NOT EXISTS reports (
          day TEXT, slot TEXT, fetched TEXT NOT NULL, data BLOB NOT NULL,
          PRIMARY KEY(day,slot));
        CREATE TABLE IF NOT EXISTS sealed_reports (
          day TEXT, slot TEXT, fetched TEXT, data BLOB NOT NULL,
          PRIMARY KEY(day,slot,fetched));
        CREATE TABLE IF NOT EXISTS aggregate_history (
          vintage TEXT, day TEXT, body TEXT, PRIMARY KEY(vintage,day));
        CREATE TABLE IF NOT EXISTS history_refresh (
          symbol TEXT PRIMARY KEY, fetched TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs (
          id INTEGER PRIMARY KEY, kind TEXT, started TEXT, finished TEXT, note TEXT);
        """)
        with db:
            yield db


def dump(obj):
    return zlib.compress(json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode(),2)


def load(blob):
    return json.loads(zlib.decompress(blob))


def save_bars(db, symbol, rows, basis='qfq', refreshed=True):
    save_packed(db,symbol,rows[-1][0],len(rows),basis,dump(rows),refreshed)


def save_packed(db,symbol,end,count,basis,blob,refreshed):
    db.execute('REPLACE INTO bars VALUES(?,?,?,?,?,?)',
               (symbol,now().isoformat(),end,count,basis,blob))
    if refreshed:
        db.execute('REPLACE INTO history_refresh VALUES(?,?)',(symbol,now().isoformat()))
    db.execute('DELETE FROM pending WHERE symbol=?',(symbol,))
