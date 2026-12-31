"""Optional, independent research cron jobs. No upstream job invocation."""
import os
import sys
from . import OUT
import signal_store as store

def run(job):
    now=store.now_local()
    day=now.date().isoformat()
    if job in ('observe','audit') and store.trading_day(day) is not True:
        return 0
    if job in ('research','review','papers') and 9<=now.hour<16:
        raise RuntimeError('research jobs run outside trading hours')
    if job=='papers':
        from .papers import run
        result=run()
        print('literature',result['status'],len(result['papers']))
        return 0
    if job=='research':
        from . import lab, lane
        # An input outage cannot silently erase the last verified source archive.
        if not (OUT/'papers.json').exists():
            from .papers import run
            run(offline=True)
        lab.cycle()
        result=lane.run(True)
        return int(bool(result['errors']))
    if job=='review':
        from .review import review
        return review()
    if job=='observe':
        from .lane import run
        outcome=run()
        print(day,'lane',outcome['status'],len(outcome['accounts']))
        return int(bool(outcome['errors']))
    if job=='audit':
        from . import lab,lane
        with store.file_lock(OUT/'lane.lock'):
            active=lane.manifest(OUT)
            marks=lab.read(OUT/'lane.json')
            expected=[item for item in active['items'] if item['born']<day]
            if marks['manifest']!=active['checksum'] or marks['errors']:
                raise ValueError('manifest/ledger mismatch')
            for item in expected:
                saved=lab.read(OUT/'books'/(item['id']+'.json'))
                lane.validate(saved,item,lane.release())
                if saved['date']!=day:
                    raise ValueError('no fresh observation')
            print(day,'accounts verified',len(expected))
        return 0
    raise ValueError('unknown job')


def main(job):
    out=OUT/'jobs'
    out.mkdir(exist_ok=True,parents=True,mode=0o700)
    if job not in ('observe','review','research','papers','audit'):
        raise ValueError('unrecognized job')
    with store.file_lock(out/(job+'.lock')):
        path=out/(job+'.json')
        status=dict(started=store.now_local().isoformat(),status='running',job=job)
        store.atomic_json(path,status)
        try:
            code=run(job)
        except Exception as exc:
            status['error']=type(exc).__name__
            code=1
        status.update(finished=store.now_local().isoformat(),status='failed' if code else 'ok')
        store.atomic_json(path,status)
        print(status)
        return code


if __name__=='__main__':
    os.umask(0o077)
    raise SystemExit(main(sys.argv[1]))
