"""Install only the optional local read-only data collection schedule."""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT/'data'/'rsi_lab'
TAG = '# stock-rsi-lab-v1'
JOBS = (('50,51,55 14','quotes'), ('5 15','quotes'),
        ('51,53,56 14','observe record'), ('8 15','observe settle'))


def block():
    prefix = ' * * 1-5 cd /root/stock && umask 077 && /usr/bin/timeout 45 /usr/bin/python3.8 -B -m rsi_lab.'
    return TAG+'\n'+''.join(time+prefix+cmd+' >> data/rsi_lab/jobs.log 2>&1\n' for time,cmd in JOBS)


def read():
    return subprocess.check_output(['/usr/bin/crontab','-l'])


def install():
    if ROOT!=Path('/root/stock'):
        raise ValueError('unexpected project location')
    before = read()
    new = block().encode()
    if TAG.encode() in before:
        if before.count(new)!=1:
            raise ValueError('existing block differs')
        print('unchanged')
        return
    if b'rsi_lab.' in before:
        raise ValueError('possibly duplicated schedule')
    PRIVATE.mkdir(exist_ok=True,mode=0o700)
    fd,path = tempfile.mkstemp(prefix='crontab-before-',dir=str(PRIVATE))
    with os.fdopen(fd,'wb') as fp:
        fp.write(before)
        fp.flush()
        os.fsync(fp.fileno())
    if read()!=before:
        raise RuntimeError('concurrent change, stopped')
    after = before+(b'' if before.endswith(b'\n') else b'\n')+new
    subprocess.run(['/usr/bin/crontab','-'],input=after,check=True)
    if read()!=after:
        raise RuntimeError('verify schedule manually')
    print('verified; previous entries preserved; backup',Path(path).name)


if __name__=='__main__':
    install()
