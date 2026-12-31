"""Offline, as-of roster diagnostic. Never treated as observed point-in-time breadth."""
from collections import Counter,defaultdict
import json
from signal_store import file_lock
from .breadth import WINDOWS
from .storage import ROOT,database,load,now


def reconstruct(db,day):
    membership=db.execute("SELECT symbols FROM membership WHERE day=?",(day,)).fetchone()
    if not membership:
        raise ValueError("missing dated membership")
    members=set(load(membership[0]))
    stats=defaultdict(Counter)
    for code,blob in db.execute("SELECT symbol,payload FROM bars"):
        if code not in members:
            continue
        rows=load(blob)
        prefix=[0.]
        for n,row in enumerate(rows):
            stamp,_,close=row[:3]
            if stamp>day:
                raise ValueError("history ends after declared vintage")
            prefix.append(prefix[-1]+close)
            counts=stats[stamp]
            counts['observed']+=1
            if n>0:
                counts['comparable']+=1
                counts['up']+=close>rows[n-1][2]
                counts['down']+=close<rows[n-1][2]
            for k in WINDOWS:
                if n+1>=k:
                    counts[k]+=1
                    counts[-k]+=close*k > prefix[-1]-prefix[-k-1]+1e-8
    result=[]
    for dt,cnt in sorted(stats.items()):
        report={k:cnt[k] for k in ('observed','up','down','comparable')}
        for n in WINDOWS:
            report['ma%d'%n]=dict(above=cnt[-n],eligible=cnt[n],
                                  ratio=cnt[-n]/cnt[n] if cnt[n] else None)
        result.append((day,dt,json.dumps(report,allow_nan=False,separators=(',',':'))))
    with db:
        db.executemany("REPLACE INTO aggregate_history VALUES(?,?,?)",result)
    return len(result)


if __name__=='__main__':
    with file_lock(ROOT/'reconstruct.lock'),database() as conn:
        print('reconstructed dates',reconstruct(conn,now().date().isoformat()))
