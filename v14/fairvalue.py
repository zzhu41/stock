"""Optional local feed for point-in-time NAVs. Never promote a vendor estimate.

Data is supplied by a separately entitled local provider. Both the allowlist
and dated observations must be present, restrictive, and in the same timezone.
No tokens, network requests or post-hoc NAV reconstruction.
"""
from datetime import datetime
from math import isfinite
from pathlib import Path
import os
import stat
import signal_store as store

BASE = store.ROOT/'data'/'fair_value'
ALLOWED = ('513100','513120')


def private_json(path):
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid()
            or info.st_mode & 0o077 or info.st_size>65536):
        raise ValueError('untrusted file')
    return store.read_json(path)


def read(quotes,day,base=BASE):
    if not quotes or not base.is_dir():
        return {}
    try:
        config=private_json(base/'providers.json')
        feed=private_json(base/(day+'.json'))
        if feed['date']!=day or feed['basis']!='CNY_per_share':
            return {}
    except (OSError,TypeError,KeyError,ValueError):
        return {}
    result={}
    for code in ALLOWED:
        try:
            x=feed['values'][code]
            if (not config[code] or config[code]!=x['provider'] or x['verified'] is not True
                    or type(x['iopv']) not in (int,float) or not isfinite(x['iopv']) or x['iopv']<=0):
                continue
            at,received=[datetime.fromisoformat(x[k]) for k in ('iopv_at','received_at')]
            now=datetime.fromisoformat(quotes[code]['timestamp']).replace(tzinfo=store.TZ)
            if (at.tzinfo is None or received.tzinfo is None or at.astimezone(store.TZ).date().isoformat()!=day
                    or not at<=received<=now or (now-at).total_seconds()>60):
                continue
            result[code]=dict(iopv=x['iopv'],iopv_at=at.isoformat(),iopv_trusted=True,
                              received_at=received.isoformat(),provider=x['provider'])
        except (TypeError,KeyError,ValueError,OverflowError):
            continue
    return result
