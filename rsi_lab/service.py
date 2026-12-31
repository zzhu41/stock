"""Bounded isolated cron tasks, with durable outcomes for the local dashboard."""
import os
import subprocess
import sys
from pathlib import Path
import signal_store as store

ROOT=store.ROOT/'data/rsi_lab'
JOBS={
    'market':(180,'market_hub','collect'),
    'nightly':(520,'market_hub','nightly','--limit','300','--seconds','300'),
    'shadow':(36,'v14'),
    'replay':(480,'rsi_lab.replay'),
    'audit':(120,'rsi_lab.ops','--rebuild'),
    'weekly':(180,'rsi_lab.ops','--weekly'),
    'monthly':(1000,'rsi_lab.cycle','--monthly'),
    'review':(650,'rsi_lab.cycle'),
    'health':(90,'rsi_lab.ops'),
}


def run(name):
    budget,module,*args=JOBS[name]
    now=store.now_local()
    day=now.date().isoformat()
    if day<'2027-01-04' or (name not in ('weekly','monthly','health') and store.trading_day(day) is False):
        return 0
    folder=ROOT/'jobs'
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    with store.file_lock(folder/(name+'.lock')):
        status=dict(job=name,day=day,started_at=now.isoformat(),status='running',budget=budget)
        path=folder/(name+'.json')
        store.atomic_json(path,status)
        try:
            cp=subprocess.run([sys.executable,'-B','-m',module,*args],cwd=str(store.ROOT),
               stdin=subprocess.DEVNULL,timeout=budget,
               env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))
            rc=cp.returncode
        except (subprocess.TimeoutExpired,OSError) as ex:
            status['failure']=type(ex).__name__
            rc=1
        status.update(finished_at=store.now_local().isoformat(),status='ok' if rc==0 else 'failed',rc=rc)
        store.atomic_json(path,status)
    if name in ('review','monthly','nightly','market') and (name!='market' or now.hour>=15):
        run('health')
    return rc


if __name__=='__main__':
    os.umask(0o077)
    raise SystemExit(run(sys.argv[1]))
