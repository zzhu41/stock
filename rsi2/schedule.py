"""Preserve all existing jobs, install/remove only this exact independent block."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from . import ROOT,OUT
from rsi_lab.schedule import read

TAG='# stock-rsi2-shadow-v1'
JOBS=(('51,53 14 * * 1-5',0,45,'observe'),
      ('54 14 * * 1-5',34,24,'observe'),
      ('7 15 * * 1-5',0,90,'audit'),
      ('5 20 * * 6',0,180,'papers'),
      ('25 20 * * 1-5',0,120,'review'),
      ('10 21 28 * *',0,1000,'research'))

def block():
    lines=[TAG]
    for at,delay,limit,task in JOBS:
        start=at+' cd /root/stock && umask 077 && '
        if delay:
            start+= '/usr/bin/sleep '+str(delay)+' && '
        lines.append(start+'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /usr/bin/timeout -k 5 '+
            str(limit)+' /usr/bin/python3.8 -B -m rsi2.jobs '+task+' >> data/rsi2/schedule.log 2>&1')
    return ('\n'.join(lines)+'\n').encode()


def edit(before,remove):
    packet=block()
    if TAG.encode() in before:
        if before.count(packet)!=1 or before.count(TAG.encode())!=1:
            raise ValueError('scheduler already changed')
        return before.replace(packet,b'') if remove else before
    if remove:
        return before
    if b'-m rsi2.jobs ' in before:
        raise ValueError('conflicting RSI2 entry')
    return before+(b'' if before.endswith(b'\n') else b'\n')+packet


def install(remove=False):
    if ROOT!=Path('/root/stock'):
        raise ValueError('deployment path')
    old=read()
    new=edit(old,remove)
    if old==new:
        print('unchanged')
        return
    OUT.mkdir(exist_ok=True,parents=True,mode=0o700)
    fd,file=tempfile.mkstemp(dir=OUT,prefix='crontab-before-')
    with os.fdopen(fd,'wb') as fp:
        fp.write(old)
        fp.flush()
        os.fsync(fp.fileno())
    if read()!=old:
        raise RuntimeError('concurrent edit')
    subprocess.run(['/usr/bin/crontab','-'],input=new,check=True)
    if read()!=new:
        raise RuntimeError('failed verification')
    print('verified',len(JOBS),'jobs; backup',Path(file).name)


if __name__=='__main__':
    if sys.argv[1:] not in ([],['--remove']):
        raise SystemExit(2)
    install('--remove' in sys.argv)
