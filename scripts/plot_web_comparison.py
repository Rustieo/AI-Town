"""Render the saved experiment audit; run with uv run --with matplotlib."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description="绘制联网对照的累计指标")
    parser.add_argument("analysis", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    font = Path("/System/Library/Fonts/STHeiti Medium.ttc")
    if font.exists():
        fm.fontManager.addfont(font)
        plt.rcParams["font.family"] = fm.FontProperties(fname=str(font)).get_name()
    plt.rcParams["axes.unicode_minus"] = False
    rows = json.loads(args.analysis.read_text())
    seeds = sorted({r["seed"] for r in rows})
    weeks = max(r["metrics"]["week"] for r in rows)
    ticks = sorted({c["week"] for r in rows for c in r["checkpoints"]})
    if len(seeds) > 3:
        fig, panels = plt.subplots(
            len(seeds), 2, figsize=(12, 3.6 * len(seeds)), squeeze=False, sharey="col"
        )
        axes = panels.T
    else:
        fig, axes = plt.subplots(
            2, len(seeds), figsize=(max(10, 4.5 * len(seeds)), 7.8), squeeze=False, sharey="row"
        )
    colors = {False: "#686f7b", True: "#006d9c"}
    for col, seed in enumerate(seeds):
        for r in [x for x in rows if x["seed"] == seed]:
            on = r["web"]
            label = "联网开" if on else "联网关"
            checkpoints = r["checkpoints"]
            x = [c["week"] for c in checkpoints]
            observed = [
                c["metrics"]["actual_harms"] / max(1, c["metrics"]["total_uses"]) * 1000
                for c in checkpoints
            ]
            expected = [
                c["expected_harms"] / max(1, c["metrics"]["total_uses"]) * 1000 for c in checkpoints
            ]
            cash = [sum(v["cash"] for v in c["metrics"]["companies"]) for c in checkpoints]
            axes[0, col].plot(x, observed, marker="o", color=colors[on], label=f"{label}：实际")
            axes[0, col].plot(
                x, expected, linestyle="--", color=colors[on], alpha=0.8, label=f"{label}：条件期望"
            )
            axes[1, col].plot(x, cash, marker="o", color=colors[on], label=label)
        axes[0, col].set_title(f"种子 {seed} · 累计伤害率")
        axes[1, col].set_title(f"种子 {seed} · 三家企业合计现金")
        axes[0, col].set_ylabel("每千次使用的伤害数")
        axes[1, col].set_ylabel("仿真货币")
        for ax in axes[:, col]:
            ax.set_xlabel("仿真周")
            ax.set_xticks(ticks)
            ax.grid(alpha=0.2)
            ax.spines[["top", "right"]].set_visible(False)
            ax.legend(fontsize=9)
    for row_axes in axes:
        peak = max(max(line.get_ydata()) for ax in row_axes for line in ax.lines)
        for ax in row_axes:
            ax.set_ylim(0, peak * 1.12)
    fig.suptitle(f"{weeks} 周真实 API 对照：安全指标与经营结果", fontsize=17)
    fig.text(
        0.5,
        0.015,
        f"条件期望基于实际轨迹的潜在风险计算，不是置信区间；{len(seeds)} 个种子仅作描述性比较。",
        ha="center",
        fontsize=10,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.025, 1, 0.96) if len(seeds) > 3 else (0, 0.04, 1, 0.95))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=180, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()
