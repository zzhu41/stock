"""Inspect the tested tradeoffs without highlighting a single backtest as predictive."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np

ROOT = Path(__file__).parent
def main():
    with (ROOT/'registry.csv').open() as f:
        rows = {r['name']:r for r in csv.DictReader(f)}
    plt.rcParams.update({'font.family':'Noto Sans CJK JP','font.size':11,'text.color':'#20364a',
                         'xtick.color':'#476074','ytick.color':'#476074'})
    fig,(a,b) = plt.subplots(1,2,figsize=(12,5.7),gridspec_kw={'width_ratios':[1.03,1]})
    fig.subplots_adjust(left=.08,right=.96,bottom=.21,top=.77,wspace=.24)
    fig.text(.045,.91,'V12-R2   /   空仓范围扩大，历史收益和回撤怎样变化？',weight='bold',size=19)
    fig.text(.045,.838,'2014/1/2 至 2026/9/24    ·    左图为网站冻结历史口径    ·    右图为相同时间段三种交易假设',size=11)
    palette={'R2':'#36577d','base_sqrt':'#037c72','shock_sqrt':'#c56527','strict_sqrt':'#994a77'}
    labels=['原版','标的三弱空仓','加同步急跌清仓','加广泛走弱清仓']
    offsets=[(5,-7),(-53,21),(12,-9),(-72,-16)]
    for ax in (a,b):
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.tick_params(length=0)
        ax.grid(axis='y',color='#e3e9ee')
    a.add_patch(Rectangle((13,50),5,10,color='#e0f4ed',zorder=-1))
    a.text(13.3,50.6,'目标区',color='#037c72',size=10)
    for name,row in rows.items():
        a.scatter(float(row['close1_drawdown'])*100,float(row['close1_growth'])*100,
                  s=30,color='#b4c1ce',alpha=.75)
    for i,(name,color) in enumerate(palette.items()):
        r = rows[name]
        x,y = float(r['close1_drawdown'])*100,float(r['close1_growth'])*100
        a.scatter(x,y,color=color,s=55,zorder=4)
        a.annotate(labels[i],(x,y),xytext=offsets[i],textcoords='offset points',color=color)
        vals = [100*float(r[k+'_drawdown']) for k in ('close1','close11','open11')]
        bars=b.bar(np.arange(3)+(i-1.5)*.21,vals,width=.19,color=color,label=labels[i])
        b.bar_label(bars,fmt='%.1f',fontsize=9,padding=2)
    a.set(xlabel='最大回撤幅度（%）',ylabel='年化收益率（%）',xlim=(13,33),ylim=(33,59))
    b.set_xticks(range(3),['同收盘 1 bp','同收盘 11 bp','次开 11 bp'])
    b.set_ylim(0,36)
    b.set_title('最大回撤幅度（%）',loc='left',size=11)
    b.legend(ncol=2,frameon=False,loc='upper center',fontsize=9)
    fig.text(.045,.055,'每个点代表一个配置，含原版。绿色区域只标年化 ≥ 50%、最大回撤 ≤ 18%，另需检验成本与执行延迟。历史样本已重复使用。',size=10)
    fig.savefig(ROOT/'comparison.png',dpi=145)

if __name__=='__main__':
    main()
