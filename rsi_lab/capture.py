"""Archive one committed V12-R2 decision and its 11 contemporaneous ETF observations.

Run after the final generation attempt. Reads only the local canonical journal and
the completed, pre-signal price cache. No network, messages or production writes.
"""
import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import tempfile

import signal_store as store
from v10_live import data
from v12_live.constants import ASSETS, CANDIDATE_HASH, CANDIDATE_ID, STRATEGY_ID
from v12_live.ledger import validate_state

OUT = store.ROOT / "data/rsi_lab/daily"
FIELDS = ("valid", "bars", "ret1", "mom5", "mom20", "mom60", "vol20",
          "prior_vol20", "prior_vol60", "ma180", "ma250", "score", "volume_ratio")
IDENTITY = dict(strategy_id=STRATEGY_ID, candidate_id=CANDIDATE_ID, candidate_hash=CANDIDATE_HASH)
CARD = re.compile(r"^\s*(513100|513120) .*?溢价 .*?现价 ([.\d]+) / 净值 ([.\d]+)@([-\d]+)",re.M)


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def number(x):
    require(type(x) in (int, float) and math.isfinite(x), "missing/non-finite market value")
    return x


def stamp(value):
    dt = datetime.fromisoformat(value)
    return dt.astimezone(store.TZ) if dt.tzinfo else dt.replace(tzinfo=store.TZ)


def premiums(text, day):
    result = {}
    for code,px,nav,date in CARD.findall(text.partition("【影子")[0]):
        data._date(date)
        price, nav = number(float(px)), number(float(nav))
        require(code not in result and date <= day and min(price,nav)>0, "invalid premium observation")
        result[code] = dict(card_price=price, published_nav=nav, reference_date=date,
                            spread=price/nav-1)
    return result


def market():
    seed = data._load_seed()
    return seed, data._read_state(data.CACHE_DIR / "completed.json", seed)


def build(journal, day, now, seed, state):
    """Construct a feature snapshot. No outcomes after commit may enter this object."""
    require(journal and journal["date"] == day and store.primary_target(journal) in ASSETS,
            "no same-day primary journal")
    a = journal["account_states"][store.PRIMARY_ACCOUNT]
    validate_state(a)
    decision, meta = a["last_decision"], a["data_metadata"]
    diag = decision["diagnostics"]
    commit = stamp(journal["committed_at"])
    require(commit <= now and commit.date().isoformat() == day and store.execution_window(commit),
            "invalid journal clock")
    require(decision["signal_date"] == meta["signal_date"] == meta["provisional_date"] == day
            and all(decision[k]==v for k,v in IDENTITY.items()) and decision["executable"]
            and decision["target"] == a["holding"] == journal["target"], "invalid model identity")
    require(state["last_completed"] == meta["completed_through"] < day and
            state["seed_manifest_sha256"] == meta["seed_manifest_sha256"] == seed["manifest_hash"],
            "completed data do not match the decision cutoff")
    require(set(diag["indicators"]) == set(meta["quote_timestamps"]) == set(ASSETS),
            "incomplete signal universe")
    dates = [e["date"] for e in a["events"]]
    require(dates and dates[-1] == day and dates == sorted(set(dates)), "invalid virtual event dates")
    gaps = sorted(d for d in state["calendar"] if dates[0] <= d < day and d not in dates)
    refs = premiums(journal["text"],day)
    assets, stamps = {}, []
    for code in ASSETS:
        src = diag["indicators"][code]
        row = {field:number(src[field]) for field in FIELDS}
        mark = number(src["close"])
        prior = seed["tr"][code] + state["assets"][code]["tr"]
        require(len(prior)+1 == row["bars"] and prior[-1][0] == diag["prior_quote_dates"][code] < day
                and mark>0 and row["volume_ratio"]>0 and
                math.isclose(mark/prior[-1][2]-1,row["ret1"],abs_tol=1e-12),
                "price history mismatch")
        quote = stamp(meta["quote_timestamps"][code])
        require(quote.date().isoformat() == day and 0 <= (commit-quote).total_seconds() <= data.MAX_AGE_SECONDS,
                "quote after commit or stale")
        stamps.append(quote)
        receipt = meta["receipts"][code]
        raw = receipt.get("raw_quote_info") or {}
        opening = None
        if raw.get("date")==day and raw.get("open") is not None:
            opening = number(raw["open"])
            require(opening>0,"invalid raw open")
        px, qty = None, None
        if code == a["holding"]:
            px,qty = number(a["mark_raw_price"]),number(a["quote_volume"])
            require(px>0 and qty>0 and stamp(a["quote_timestamp"])==quote,"invalid holding mark")
        for n in (5,20,500):
            row["ma"+str(n)] = (mark*n/(sum(r[2] for r in prior[-n+1:])+mark)-1
                                if len(prior)>=n-1 else None)
        row.update(timestamp=quote.isoformat(), prior_date=prior[-1][0], tr_mark=mark,
                   raw_open=opening, raw_price=px, raw_volume=qty, premium=refs.get(code),
                   implied_seed_volume=row["volume_ratio"]*sum(r[3] for r in prior[-20:])/20.,
                   provisional_anchor=bool(receipt.get("current_qfq_open_anchor_provisional")))
        assets[code] = row
    skew = (max(stamps)-min(stamps)).total_seconds()
    require(skew <= data.MAX_QUOTE_SKEW_SECONDS,"asynchronous quotes")
    model = dict(IDENTITY,target=decision["target"], previous=decision["previous_holding"],
                 panic=bool(decision["panic"]), crash=bool(decision["crash"]),
                 locked=bool(decision["lock_active"]), bull=bool(diag["bull"]),
                 virtual_nav=number(a["nav"]))
    require(model["previous"] in (*ASSETS,None),"unknown previous ETF")
    quality = dict(completed_through=state["last_completed"], quote_skew_seconds=skew,
                   prior_missing_signals=gaps,calendar_known=store.trading_day(day) is not None,
                   raw_price_count=sum(a["raw_price"] is not None for a in assets.values()),
                   premium_count=len(refs))
    return dict(version=1,date=day,signal_id=journal["signal_id"],committed_at=commit.isoformat(),
                captured_at=now.isoformat(),model=model,assets=assets,quality=quality)


def verify(path, day):
    obj = store.read_json(path)
    require(obj and obj.get("checksum")==store.record_digest(obj) and obj["version"]==1
            and obj["date"]==day and set(obj["assets"])==set(ASSETS)
            and all(obj["model"][k]==v for k,v in IDENTITY.items()),"snapshot verification failed")
    return obj


def archive(payload, directory=OUT):
    """Atomic, write-once publication even when two processes race."""
    day = payload["date"]
    data._date(day)
    path = directory / (day+".json")
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,tmp = tempfile.mkstemp(dir=str(directory),prefix=".pending-")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(dict(payload,checksum=store.record_digest(payload)),f,ensure_ascii=False,
                      sort_keys=True,indent=2,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp,path)
        except FileExistsError:
            old = verify(path,day)
            prior = {k:v for k,v in old.items() if k not in ("captured_at","checksum")}
            require(prior=={k:v for k,v in payload.items() if k!="captured_at"},"same-day conflict")
            return "unchanged"
        folder = os.open(str(directory),os.O_RDONLY|os.O_DIRECTORY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
        return "archived"
    finally:
        os.unlink(tmp)


def capture(day=None, directory=OUT):
    now = datetime.now(store.TZ)
    day = day or now.date().isoformat()
    data._date(day)
    require(day <= now.date().isoformat(),"future date")
    if store.trading_day(day) is False:
        return dict(date=day,status="market_closed")
    journal = store.load_journal()
    require(journal and journal["date"]==day,"no same-day journal")
    obj = build(journal,day,now,*market())
    return dict(date=day,status=archive(obj,directory),assets=len(obj["assets"]),quality=obj["quality"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--date")
    group.add_argument("--verify",metavar="YYYY-MM-DD")
    args = parser.parse_args()
    try:
        if args.verify:
            data._date(args.verify)
            obj = verify(OUT/(args.verify+".json"),args.verify)
            result = dict(date=args.verify,status="verified",assets=len(obj["assets"]),quality=obj["quality"])
        else:
            result = capture(args.date)
    except Exception as error:
        # Never echo arbitrary account strings, source payloads or paths into cron logs.
        print(json.dumps(dict(status="failed",error=type(error).__name__)))
        return 1
    print(json.dumps(result))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
