"""Plot committed virtual marks and fixed-window opportunity cost."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

ROOT = Path(__file__).parent


def rows(name):
    with (ROOT / name).open() as f:
        return list(csv.DictReader(f))


def main():
    src = rows('marks.csv')
    dates = [r['date'] for r in src]
    dates.insert(dates.index('2026-12-30'), '2026-12-29')
    x = [dates.index(r['date']) for r in src]
    y = np.array([float(r['nav']) for r in src])
    dips = [r for r in rows('segments.csv') if r['dip_channel']]
    ink, blue, red, green = '#172e48', '#2357a0', '#bc562f', '#08786e'
    pal = {'深跌':green, '量能恐慌':red}
    plt.rcParams.update({'font.family':'Noto Sans CJK JP', 'text.color':ink,
                         'xtick.color':ink, 'ytick.color':ink, 'font.size':11})
    fig, (a,b) = plt.subplots(2,1,figsize=(11,7.6),gridspec_kw={'height_ratios':[1.15,1]})
    fig.subplots_adjust(left=.15,right=.96,top=.83,bottom=.108,hspace=.56)
    fig.text(.048,.928,'V12-R2    |    量能与深跌抄底的换仓效果分化',size=20,weight='bold')
    fig.text(.05,.875,'2026 年 9 月 29 日至 12 月 31 日    ·    14:50 虚拟账户    ·    累计 −1.92%    ·    最大回撤 18.02%',size=12)
    for ax in [a,b]:
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0,pad=8)
        ax.set_axisbelow(True)
    a.grid(axis='y',color='#dee5ed')
    a.axhline(1,color='#7d8b99',ls=':',lw=1)
    for r in dips:
        a.axvspan(dates.index(r['start']),dates.index(r['end']),color=pal[r['dip_channel']],alpha=.11,lw=0)
    for i,j in zip(range(len(y)-1),range(1,len(y))):
        a.plot(x[i:j+1],y[i:j+1],lw=2.4,ls='--' if x[j]-x[i]>1 else '-',color=blue)
    a.scatter(x,y,s=10,color=blue,zorder=4)
    for i,offset in [(y.argmax(),(.4,.014)),(y.argmin(),(1.2,-.004)),(len(y)-1,(-4,.015))]:
        a.text(x[i]+offset[0],y[i]+offset[1],f'{y[i]:.4f}',color=blue,weight='bold')
    a.set_xlim(0,62.5)
    a.set_ylim(.824,1.075)
    ticks = [0,7,18,28,36,45,57,62]
    a.set_xticks(ticks,[dates[i][5:].replace('-','/') for i in ticks])
    a.set_ylabel('虚拟净值',rotation=0,labelpad=36,color=ink)
    a.legend(handles=[Patch(color=c,alpha=.25,label=k+'抄底') for k,c in pal.items()],
             ncol=2,frameon=False,loc='upper right')
    b.set_title('同一进出日期，换成抄底标的比留在原仓多赚了多少？（百分点）',loc='left',pad=15,weight='bold')
    names = {'159915':'创业板','588080':'科创50','512400':'有色金属','563300':'中证2000'}
    for j,r in enumerate(dips):
        v = 100*float(r['edge'])
        col = pal[r['dip_channel']]
        b.barh(j,v,height=.56,color=col)
        b.text(v+(.18 if v>0 else -.18),j,f'{v:+.2f}',va='center',ha='left' if v>0 else 'right',color=col,weight='bold')
    b.axvline(0,color=ink,lw=.8)
    b.set_yticks(range(len(dips)),[r['start'][5:].replace('-','/')+'  '+names[r['code']] for r in dips])
    b.invert_yaxis()
    b.set_xlim(-5.5,12.5)
    b.grid(axis='x',color='#dee5ed')
    fig.text(.05,.026,'12/29 缺信号，虚线连接前后观测。下图计入两端换仓费，固定下一目标，仅比较该段机会成本。每类只有 3 笔。',size=10)
    fig.savefig(ROOT/'review.png',dpi=145)


if __name__=='__main__':
    main()
