"""Reproduce the six full-period comparisons from the study's aggregate CSV."""
import csv
import json
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
from matplotlib import colors, font_manager, pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np

HERE = Path(__file__).resolve().parent
CLOCKS = (("close", 1), ("open", 11), ("lag", 11))
TITLES = ("理想同收盘", "下一交易日开盘", "延迟一个收盘")
DIPS = ("原版", "持续走弱退出", "反弹止盈", "冲击与量能", "MA500 定仓",
        "分步试仓", "偏离分位", "RSI 确认", "MA500 触发")
TOPS = ("原版", "高点回撤", "MA500 分位", "动量分歧", "过热止盈", "波动冲击", "市场广度", "放量下跌")
MODEL = re.compile(r"B([0-8])T([0-7])")
INK, MUTED = "#132C40", "#425F77"
SCALE = colors.LinearSegmentedColormap.from_list(
    "relative", ["#972F1B", "#E79772", "#F5F6F6", "#6AC4B7", "#006657"], N=257)


def read_results(directory):
    """Index by model and scenario rather than assuming a particular CSV order."""
    chosen = json.loads((directory / "selection.json").read_text(encoding="utf-8"))["chosen"]
    if not MODEL.fullmatch(chosen):
        raise ValueError("Unknown selected model")
    values = np.full((2, len(CLOCKS), len(DIPS), len(TOPS)), np.nan)
    with (directory / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            match = MODEL.fullmatch(row["model"])
            if not match or row["period"] != "full":
                continue
            clock = row["clock"], float(row["bp"])
            if clock not in CLOCKS:
                continue
            b, t = map(int, match.groups())
            cell = values[:, CLOCKS.index(clock), b, t]
            if np.isfinite(cell).any():
                raise ValueError("Duplicate full-period row for " + row["model"])
            cell[:] = float(row["cagr"]), float(row["mdd"])
    if not np.isfinite(values).all() or (values[1] < 0).any() or (values[1] > 1).any():
        raise ValueError("Expected 72 complete models per clock and nonnegative drawdown fractions")
    baseline = values[:, :, 0, 0]
    delta = (values - baseline[:, :, None, None]) * 100.
    delta[1] *= -1  # A smaller drawdown is better.
    return chosen, baseline, delta


def panel(fig, x, y, data, chosen, norm, first, heading):
    ax = fig.add_axes([x, y, .259, .272])
    image = ax.imshow(data, norm=norm, cmap=SCALE, interpolation="nearest",
                      aspect="auto", origin="upper")
    ax.set_title(heading, fontsize=13, weight="bold", color=INK, pad=30)
    ax.set_xticks(range(8), [f"T{j}" for j in range(8)])
    ax.xaxis.tick_top()
    ax.set_yticks(range(9), [f"B{i}   {label}" if first else f"B{i}"
                             for i, label in enumerate(DIPS)])
    ax.tick_params(length=0, labelsize=11, pad=7, colors=MUTED)
    for spine in ax.spines.values():
        spine.set_visible(False)
    for i in range(1, 9):
        ax.axhline(i-.5, lw=1, color="white")
    for j in range(1, 8):
        ax.axvline(j-.5, lw=1, color="white")
    for (i, j), value in np.ndenumerate(data):
        rgb = np.asarray(SCALE(norm(value))[:3])
        lum = np.dot(((rgb+.055)/1.055)**2.4, [.2126, .7152, .0722])
        selected = f"B{i}T{j}" == chosen
        label = f"{value:+.2f}" if abs(value) >= .005 else "0.00"
        ax.text(j, i, label, ha="center", va="center", size=10.5,
                weight="bold" if selected else "normal", color=INK if lum > .23 else "white")
        if selected:
            ax.add_patch(Rectangle((j-.48, i-.47), .96, .94, fc="none",
                                   ec=INK, lw=2.3, zorder=5))
    return image


def build():
    chosen, baseline, delta = read_results(HERE / "results")
    # All six panels share the same scale. Very negative tail scenarios
    # otherwise drown out changes within one percentage point.
    if np.abs(delta).max() > 25.:
        raise ValueError("Comparison exceeds the displayed color scale")
    norm = colors.SymLogNorm(linthresh=1., vmin=-25., vmax=25., base=10.)
    ticks = (-25, -5, -1, -.5, 0, .5, 1, 5, 25)
    fonts = {f.name for f in font_manager.fontManager.ttflist}
    family = next(n for n in ("Noto Sans CJK SC", "Noto Sans CJK JP", "Source Han Sans SC",
                              "Microsoft YaHei", "PingFang SC", "SimHei") if n in fonts)
    plt.rcParams.update({"font.family": family, "axes.unicode_minus": False})
    fig = plt.figure(figsize=(18, 13), facecolor="white")
    fig.text(.03, .948, "抄底与盈利保护的 72 种组合", color=INK, size=23, weight="bold")
    fig.text(.03, .908, "2014-01-02 至 2026-12-14   ·   全期模拟   ·   与相同成交时点及单边费率下的 V12-R2（B0T0）比较",
             color=MUTED, size=13)
    fig.add_artist(Rectangle((.824, .944), .026, .024, transform=fig.transFigure,
                             fc="none", ec=INK, lw=2.3))
    fig.text(.859, .956, "诊断组合  " + chosen, va="center", size=14, weight="bold", color=INK)
    fig.text(.97, .908, "正值表示改善，单位为百分点", color=INK, size=13, ha="right")
    for i, (title, expression, y) in enumerate((
        ("年化收益差", "组合年化收益 − 原版年化收益", .489),
        ("最大回撤改善", "原版最大回撤 − 组合最大回撤", .083),
    )):
        fig.text(.03, y+.365, title, color=INK, size=17, weight="bold")
        fig.text(.165, y+.365, expression, color=MUTED, size=12)
        fig.text(.676, y+.365, "色标在 ±1 以内为线性，超出后为对数", color=MUTED, size=11, ha="right")
        for j, x in enumerate((.11, .409, .708)):
            heading = f"{TITLES[j]}  ·  {CLOCKS[j][1]} bp    原版 {baseline[i, j]:.2%}"
            image = panel(fig, x, y, delta[i, j], chosen, norm, j == 0, heading)
        bar = fig.colorbar(image, cax=fig.add_axes([.708, y+.375, .259, .012]),
                           orientation="horizontal", ticks=ticks, format="%g")
        bar.minorticks_off()
        bar.outline.set_visible(False)
        bar.ax.tick_params(labelsize=10, colors=MUTED, length=3, pad=2)
    fig.text(.03, .031, "行  B  抄底规则      列  T  盈利保护", color=INK, size=12, weight="bold")
    for j, label in enumerate(TOPS):
        fig.text(.243+.093*j, .031, f"T{j}  {label}", color=MUTED, size=11.2)
    fig.savefig(HERE / "comparison.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    build()
