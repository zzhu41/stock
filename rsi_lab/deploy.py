"""Install or remove just this release's jobs, preserving all existing entries."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from .schedule import PRIVATE,ROOT,read
from .service import JOBS

TAG='# stock-v14-live-v1'
SCHEDULE=(
    ('46 14 * * 1-5','market'),
    ('51,53,54 14 * * 1-5','shadow'),
    ('12 15 * * 1-5','health'),
    ('30 15 * * 1-5','market'),
    ('38 15 * * 1-5','health'),
    ('5 16 * * 1-5','replay'),
    ('18 16 * * 1-5','audit'),
    ('40 17 * * 1-5','nightly'),
    ('20 18 * * 1-5','review'),
    ('40 18 * * 5','weekly'),
    ('10 19 28 * *','monthly'),
    ('35 19 * * 1-5','health'),
)


def block():
    lines=[TAG]
    for timing,name in SCHEDULE:
        seconds=JOBS[name][0]+180
        lines.append(timing+' cd /root/stock && umask 077 && /usr/bin/timeout '+str(seconds)+
            ' /usr/bin/python3.8 -B -m rsi_lab.service '+name+' >> data/rsi_lab/jobs.log 2>&1')
    return ('\n'.join(lines)+'\n').encode()


def edit(before,remove=False):
    addition=block()
    if TAG.encode() in before:
        if before.count(addition)!=1 or before.count(TAG.encode())!=1:
            raise RuntimeError('schedule changed, refusing to overwrite')
        return before.replace(addition,b'') if remove else before
    if remove:
        return before
    if b'-m rsi_lab.service ' in before:
        raise RuntimeError('duplicate jobs')
    return before+(b'' if before.endswith(b'\n') else b'\n')+addition


def deploy(remove=False):
    assert ROOT==Path('/root/stock')
    before=read()
    after=edit(before,remove)
    if before==after:
        print('schedule unchanged')
        return
    PRIVATE.mkdir(mode=0o700,exist_ok=True,parents=True)
    fd,name=tempfile.mkstemp(dir=PRIVATE,prefix='crontab-pre-release-')
    with os.fdopen(fd,'wb') as fp:
        fp.write(before)
        fp.flush()
        os.fsync(fp.fileno())
    if read()!=before:
        raise RuntimeError('concurrent edit')
    subprocess.run(['/usr/bin/crontab','-'],input=after,check=True)
    if read()!=after:
        raise RuntimeError('verification failed')
    print('verified',len(SCHEDULE),'entries','removed' if remove else 'added','backup',Path(name).name)


if __name__=='__main__':
    if sys.argv[1:] not in ([],['--remove']):
        raise SystemExit(2)
    deploy('--remove' in sys.argv)
