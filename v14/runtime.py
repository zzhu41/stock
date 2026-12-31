"""Atomic independent virtual accounts. No network calls, sends or orders.

The daily generator archives the exact official prices after its own commit.
Both CLI and callbacks accept only that same journal and those prices. A
preview never creates an account, simulates a fill, or rewrites a past day.
"""
from datetime import datetime

import signal_store as store
from v10_live.data import _quotes
from v12_live.constants import ASSETS
from . import SCHEMA

ROOT = store.ROOT / "data/v14"
OFFICIAL = store.ROOT / "data/rsi_lab/official"
FIRST_SESSION = "2027-01-04"


class CheckError(ValueError):
    """Only curated diagnostics may leave the private ledger."""


def require(ok, message):
    if not ok:
        raise CheckError(message)


def stamp():
    return datetime.now(store.TZ)


def signed(obj):
    return dict(obj, checksum=store.record_digest(obj))


def read(path):
    obj = store.read_json(path)
    if not isinstance(obj, dict) or obj.get("checksum") != store.record_digest(obj):
        raise CheckError("V14 文件缺失或校验失败")
    return obj


def save_inputs(quotes, journal):
    """Bounded, idempotent copy of public quote fields. Never copy journal text."""
    day = journal["date"]
    now = stamp()
    require(day == now.date().isoformat() and store.execution_window(now), "错过原始报价归档窗口")
    require(store.primary_target(journal) in ASSETS and journal["checksum"] == store.record_digest(journal),
            "主信号缺失或损坏")
    clean = _quotes(quotes, day, now)
    fields = ("price", "open", "volume", "prev_close", "timestamp")
    data = {c:dict(date=day, **{k:q[k] for k in fields if k in q}) for c,q in clean.items()}
    expected = journal["account_states"][store.PRIMARY_ACCOUNT]["data_metadata"]["quote_timestamps"]
    require({c:q["timestamp"] for c,q in data.items()} == expected, "报价与主卡不一致")
    record = signed(dict(date=day,signal_id=journal["signal_id"],quotes=data))
    path = OFFICIAL/(day+".json")
    with store.file_lock(OFFICIAL/".lock"):
        if path.exists():
            require(read(path)==record,"同日原始报价冲突")
        else:
            store.atomic_json(path,record)


def _fresh(raw,day):
    now = stamp()
    require(day>=FIRST_SESSION and day==now.date().isoformat() and
            store.trading_day(day) is True and store.execution_window(now),
            "仅在已核验交易日 14:50 至 14:55 内虚拟记账")
    _quotes(raw,day,now)


def _public(result,preview):
    """Whitelist only calculated strategy fields, never paths or raw account state."""
    accounts = {}
    for name,s in result["accounts"].items():
        fields = ("name","target","intended","risk_weight","weights","reason","action",
                  "locked","lock_remaining","premium_status","desired_risk","interrupted")
        info = {k:s[k] for k in fields}
        for k in ("nav","drawdown","max_drawdown","start_date","last_return","orders"):
            info[k] = None if preview else s[k]
        info["events"] = [] if preview else [{k:event[k] for k in
            ("date","target","risk_weight","nav","ret","turnover","reason")} for event in s["events"]]
        accounts[name] = info
    return signed(dict(schema=SCHEMA,mode="preview" if preview else "forward",order_submission=False,
        accounts=accounts,**{k:result[k] for k in
                            ("date","signal_id","published_at","quote_time","market","release")}))


def public_view():
    """Read from the committed book even if a mirror could not be updated."""
    if (ROOT/"book.json").exists():
        return _public(read(ROOT/"book.json"),False)
    if (ROOT/"preview.json").exists():
        return read(ROOT/"preview.json")
    return None


def _publish(book):
    view = _public(book,False)
    store.atomic_json(ROOT/"latest.json",view)
    return view


def run(preview=False):
    from .ledger import decide_all, validate_book
    from rsi_lab import capture
    journal = store.load_journal()
    require(journal and store.primary_target(journal) in ASSETS,"当日主信号缺失")
    day = journal["date"]
    book_path = ROOT/"book.json"
    with store.file_lock(ROOT/"run.lock"):
        if book_path.exists():
            book = read(book_path)
            validate_book(book)
            require(book["date"]<=day,"账本时钟倒退")
            if book["date"]==day:
                require(book["signal_id"]==journal["signal_id"],"已封存的同日主卡不得替换")
                return _public(book,False) if preview else _publish(book)
        else:
            require(not (ROOT/"latest.json").exists(),"主账本缺失，禁止自动重置")
            book = None
        quotes = None
        if not preview:
            require(day==stamp().date().isoformat(),"没有当天正式信号")
            mirror = OFFICIAL/(day+".json")
            evidence = journal["account_states"][store.PRIMARY_ACCOUNT]["data_metadata"].get("official_quotes")
            if not mirror.exists() and evidence:
                save_inputs(evidence,journal)
            raw = read(mirror)
            if evidence:
                require(evidence==raw["quotes"], "镜像与封存报价不符")
            require(raw["date"]==day and raw["signal_id"]==journal["signal_id"],
                    "原始报价与信号不匹配")
            quotes = raw["quotes"]
            _fresh(quotes,day)
        seed,state = capture.market()
        data = capture.build(journal,day,stamp(),seed,state)
        if not preview:
            capture.archive(data)
        actions = journal["account_states"][store.PRIMARY_ACCOUNT]["data_metadata"].get("today_actions")
        valuation = journal["account_states"][store.PRIMARY_ACCOUNT]["data_metadata"].get("verified_values",{})
        result = decide_all(data,seed,state,book,quotes,actions,valuation=valuation)
        result["published_at"] = stamp().isoformat()
        if preview:
            view = _public(result,True)
            store.atomic_json(ROOT/"preview.json",view)
            return view
        result = signed(result)
        validate_book(result)

        def verify_commit():
            latest = store.load_journal()
            require(latest and latest["checksum"]==journal["checksum"],"主卡在结算期间发生变化")
            _fresh(quotes,day)

        store.atomic_json(book_path,result,validator=verify_commit)
        return _publish(result)
