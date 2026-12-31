"""Compare post-release simulations. Reads only the derived CSV."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

ROOT = Path(__file__).parent


def main():
    with (ROOT/'weights.csv').open() as fp:
        data = [r for r in csv.DictReader(fp) if r['clock']=='open']
    plt.rcParams.update({'font.family':'Noto Sans CJK JP','text.color':'#162d46',
                         'xtick.color':'#486079','ytick.color':'#486079','font.size':11})
    fig,(a,b)=plt.subplots(2,1,figsize=(11,6.6),sharex=True,gridspec_kw=dict(height_ratios=[2,1]))
    fig.subplots_adjust(top=.79,bottom=.15,left=.10,right=.885,hspace=.28)
    fig.text(.05,.917,'V12-R2    /    同一批换仓信号，动态调整风险仓位',weight='bold',size=19)
    fig.text(.05,.856,'2026 年 9 月 29 日至 12 月 30 日    ·    收盘决策，次日开盘模拟成交    ·    单边成本 11 bp',size=12)
    colors = ['#526b8c','#007b70']
    for name,label,col in zip(['R2','size_weak'],['原版','动态试仓与弱势减仓'],colors):
        rows = [r for r in data if r['model']==name]
        y = [float(r['nav11'])-1 for r in rows]
        a.plot(y,lw=2.5,label=label,color=col)
        a.text(len(y)-.4,y[-1],f'{y[-1]:+.2%}',va='center',color=col,weight='bold')
    for ax in (a,b):
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0,pad=7)
        ax.set_axisbelow(True)
        ax.grid(axis='y',color='#dde6ec')
        ax.yaxis.set_major_formatter(PercentFormatter(1,0))
    a.axhline(0,ls=':',color='#516779',lw=1)
    a.set_ylim(-.18,.105)
    a.legend(loc='upper left',frameon=False,ncol=2)
    a.set_ylabel('累计收益')
    b.set_ylabel('收盘风险仓位')
    b.set_ylim(0,1.15)
    b.set_yticks([0,.5,1])
    weight=[float(r['weight']) for r in rows]
    b.fill_between(range(len(rows)),weight,0,step='post',color='#cfe8e2')
    b.step(range(len(rows)),weight,where='post',color=colors[1],lw=1.8)
    for j,r in enumerate(rows):
        if r['reason']=='dip_entry':
            b.scatter(j,weight[j],s=30,color='#b45824',zorder=4)
            b.text(j,weight[j]-.15,f"{float(r['desired']):.1%}",ha='center',color='#8e431b',size=10)
    ticks = [0,8,19,30,36,44,55,61]
    b.set_xticks(ticks,[rows[k]['date'][5:].replace('-','/') for k in ticks])
    b.set_xlim(0,len(rows)-1)
    fig.text(.05,.034,'橙色标注为六笔抄底的首次目标仓位。收盘仓位会随行情变化。12/29 采用收盘回放，原盘中信号当日缺失。',size=10)
    fig.savefig(ROOT/'comparison.png',dpi=145)


if __name__=='__main__':
    main()
