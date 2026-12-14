"""Rebuild the pinned, completed-close comparison with python3.8 -B -m v13.plot."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.ticker import PercentFormatter
import numpy as np

from v12.reference import run_reference
from v12_live.constants import BENCHMARK, CASH, FIRST_LIVE_DATE
from .data import load_dataset
from .engine import simulate


TEAL, RUST, SLATE = "#00766D", "#BA4A24", "#65778D"
INK, MUTED = "#172F41", "#496177"
SERIES = (("V13", TEAL), ("V12-R2", RUST), ("沪深300 ETF", SLATE))


def comparison():
    arrays, meta, config = load_dataset()
    assert not meta["provisional_date"] and meta["completed_through"] == meta["dates"][-1]
    new = simulate(arrays, meta, config, start=FIRST_LIVE_DATE)
    old = run_reference(arrays, meta, config, start=FIRST_LIVE_DATE)
    dates = new["dates"]
    assert dates == old["dates"]
    benchmark = arrays["features"][-len(dates):, meta["assets"].index(BENCHMARK),
                                   meta["feature_names"].index("close")]
    nav = np.array([np.cumprod(new["returns"] + 1), np.cumprod(old["returns"] + 1),
                    benchmark / benchmark[0]])
    weights = np.array([[r["weight"] for r in new["trace"]],
                        [float(r["holding"] not in (CASH, None)) for r in old["trace"]]])
    return dates, nav - 1, nav / np.maximum.accumulate(nav, axis=1) - 1, weights, new["trace"]


def _metric(fig, title, y, numbers, fmt):
    fig.text(.795, y, title, color=INK, size=13, weight="bold")
    for j, ((name, color), value) in enumerate(zip(SERIES, numbers)):
        yy = y - .043 * (j + 1)
        fig.text(.795, yy, name, color=color, size=11.5, va="center")
        fig.text(.956, yy, format(value, fmt), color=color, size=14.5, weight="bold",
                 va="center", ha="right")


def build():
    dates, gains, drawdowns, weights, trace = comparison()
    x = np.arange(len(dates))
    fonts = {f.name for f in font_manager.fontManager.ttflist}
    family = next(n for n in ("Noto Sans CJK SC", "Noto Sans CJK JP", "Source Han Sans SC",
                              "Microsoft YaHei", "PingFang SC", "SimHei") if n in fonts)
    plt.rcParams.update({"font.family": family, "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "axes.spines.bottom": False, "axes.spines.left": False})
    fig = plt.figure(figsize=(14, 10), facecolor="white")
    fig.text(.04, .94, "V12-R2 发布后的 %d 个交易日" % len(dates), size=22, weight="bold", color=INK)
    fig.text(.04, .898, "%s 至 %s    ·    两策略均从空仓开始模拟    ·    理想同收盘成交，单边费用 1 bp，首日免费"
             % (dates[0], dates[-1]), size=12.5, color=MUTED)
    fig.add_artist(Rectangle((.774, .095), .203, .763, transform=fig.transFigure,
                             facecolor="#F3F7F9", edgecolor="none", zorder=-1))
    axes = [fig.add_axes([.078, y, .67, h]) for y, h in ((.608, .208), (.354, .178), (.123, .157))]
    ticks = ([-.15, -.10, -.05, 0, .05], [-.20, -.15, -.10, -.05, 0], [0, .5, 1])
    lims = ((-.165, .065), (-.208, .01), (-.06, 1.08))
    labels = ("累计收益", "相对区间内前期高点的回撤", "收盘后风险资产仓位")
    for i, (ax, ys, lim, label) in enumerate(zip(axes, ticks, lims, labels)):
        ax.set_title(label, loc="left", size=13.5, color=INK, fontweight="bold", pad=10)
        ax.set_xlim(-.25, x[-1] + .25)
        ax.set_yticks(ys)
        ax.set_ylim(*lim)
        ax.yaxis.set_major_formatter(PercentFormatter(1., decimals=0))
        ax.grid(axis="y", color="#E0E7ED", linewidth=.85)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, pad=8, labelsize=10.5, colors=MUTED)
        ax.set_xticks([])
        for j in range(6, len(x), 6):
            ax.axvline(j, color="#E9EEF3", linewidth=.8, zorder=0)
        if i != 2:
            ax.axhline(0, lw=1, color="#AFBDC9")
    for i, data in enumerate((gains, drawdowns)):
        for j, (name, color) in enumerate(SERIES):
            axes[i].plot(x, data[j], color=color, lw=(2.7, 2.15, 1.7)[j], label=name,
                         ls="--" if j == 2 else "-", zorder=5-j, solid_capstyle="round")
            mark = len(x)-1 if i == 0 else data[j].argmin()
            axes[i].scatter(mark, data[j, mark], color=color, s=45, edgecolors="white",
                            linewidths=1., zorder=6, clip_on=False)
    axes[0].legend(loc="lower right", bbox_to_anchor=(1., 1.02), frameon=False, ncol=3,
                   fontsize=11.5, borderaxespad=0, labelcolor="linecolor", handlelength=2.3)
    _metric(fig, "区间收益", .805, gains[:, -1], "+.2%")
    _metric(fig, "最大回撤", .525, -drawdowns.min(axis=1), ".2%")
    _metric(fig, "日均风险仓位", .273, weights[:, :-1].mean(axis=1), ".1%")
    fig.text(.795, .141, "末日仓位尚未产生收益，\n不计入均值。", color=MUTED, size=10.5, va="center")

    bottom = axes[-1]
    bottom.fill_between(x, weights[0], step="post", color="#D6EFEA")
    bottom.step(x, weights[0], where="post", color=TEAL, lw=2.2)
    bottom.step(x, weights[1], where="post", color=RUST, lw=1.8, ls="--")
    buys = [k for k, row in enumerate(trace) if row["filled"] and row["crash"]]
    bottom.scatter(buys, weights[0, buys], marker="^", s=88, color=TEAL, edgecolors="white",
                   zorder=6, label="V13 抄底买入")
    bottom.legend(loc="lower right", bbox_to_anchor=(1., 1.02), borderaxespad=0,
                  fontsize=11, frameon=False, labelcolor=TEAL, handletextpad=.25)
    # Highlight settled exits and realized position reductions, not requests.
    for k, row in enumerate(trace):
        if not row["filled"] or row["reason"] not in ("dip_failure", "dip_profit"):
            continue
        day = row["date"][5:].replace("-", "/")
        if row["reason"] == "dip_failure":
            text = day + " 转入货币 ETF"
            offset = (-10, 22)
        else:
            text = day + " 减至 %.1f%%" % (100 * row["weight"])
            offset = (-10, -22)
        bottom.scatter(k, row["weight"], color=INK, edgecolors="white", zorder=6, s=44)
        bottom.annotate(text, (k, row["weight"]), xytext=offset, textcoords="offset points",
                        va="center", ha="right", color=INK, size=10.5,
                        arrowprops=dict(arrowstyle="-", color=MUTED, lw=.9, shrinkB=4, relpos=(.88, .5)))
    bottom.set_xticks(x[::6], [day[5:].replace("-", "/") for day in dates[::6]])
    fig.text(.04, .038, "按交易日等距展示。风险仓位为非货币 ETF 的市值占比，余仓持有 511880。"
             "沪深300 ETF（510300）按同期总回报买入持有。", color=MUTED, size=11)
    fig.savefig(Path(__file__).with_name("comparison.png"), dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    build()
