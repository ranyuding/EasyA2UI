"""Draw the formal deadline curve and its paired simultaneous band."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.ticker import MultipleLocator, PercentFormatter

COLORS = {
    "L1": "#637687",
    "L2": "#879963",
    "L3": "#9A79A8",
    "L4": "#6C686D",
    "L5": "#B04B17",
    "L6": "#006F85",
}


def draw(report, output):
    curve = report["terminal_by_inclusive_executor_deadline"]
    seconds = [r["seconds"] for r in curve]
    assigned = report["assigned_per_arm"]
    figure, (counts, difference) = plt.subplots(
        1, 2, figsize=(10.2, 4.0), gridspec_kw={"width_ratios": [1.13, 1]}
    )
    for axis in (counts, difference):
        axis.spines[["top", "right"]].set_visible(False)
        axis.tick_params(labelsize=9)
        axis.grid(axis="y", color="#DCE4E9", linewidth=0.7)
        axis.set_axisbelow(True)
        axis.set_xlabel("Original executor deadline (s)")
    for arm, color in COLORS.items():
        observed = [r["confirmed"][arm] for r in curve]
        counts.step(
            seconds,
            observed,
            where="post",
            label=arm,
            color=color,
            linewidth=2.2 if arm in {"L5", "L6"} else 1.3,
        )
    counts.set(
        xlim=(0, max(seconds)),
        ylim=(0, 75),
        ylabel=f"Confirmed final cards / {assigned}",
    )
    counts.xaxis.set_major_locator(MultipleLocator(4))
    counts.legend(loc="lower right", ncol=3, fontsize=8, frameon=False)
    counts.set_title(
        "A   Six-arm cumulative results", loc="left", fontsize=11, fontweight="bold"
    )

    rates = [(r["confirmed"]["L6"] - r["confirmed"]["L5"]) / assigned for r in curve]
    lo, hi = zip(*report["paired_simultaneous_band"]["band_by_second"], strict=True)
    difference.fill_between(
        seconds,
        lo,
        hi,
        step="post",
        color="#BBDAE2",
        alpha=0.8,
        label="95% simultaneous band",
    )
    difference.axhline(0, color="#5B6770", linewidth=0.8, linestyle="--")
    difference.step(
        seconds,
        rates,
        where="post",
        linewidth=2.2,
        color=COLORS["L6"],
        label="Observed paired difference",
    )
    difference.set(xlim=(2, 10), ylabel="L6 minus L5 (percentage points)")
    difference.yaxis.set_major_formatter(PercentFormatter(1, decimals=0, symbol=""))
    difference.xaxis.set_major_locator(MultipleLocator(1))
    difference.legend(loc="upper right", fontsize=8, frameon=False)
    difference.set_title(
        "B   Paired difference near first completions",
        loc="left",
        fontsize=11,
        fontweight="bold",
    )
    figure.tight_layout(pad=1.6)
    figure.savefig(output, dpi=210, facecolor="white")
    plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.table.read_bytes()), args.output)
