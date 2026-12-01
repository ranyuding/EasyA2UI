"""Plot paired finite-cohort bounds over both declared resource caps."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.colors import LinearSegmentedColormap


def draw(report, output):
    indexed = {(row["seconds"], row["total_tokens"]): row for row in report["grid"]}
    deadlines = list(dict.fromkeys(t for t, _ in indexed))
    caps = list(dict.fromkeys(c for _, c in indexed))
    bounds = [
        [indexed[t, c]["l6_minus_l5_missingness_bounds_tasks"] for c in caps]
        for t in deadlines
    ]
    guaranteed = [[lo if lo > 0 else min(0, hi) for lo, hi in row] for row in bounds]
    magnitude = max(abs(entry) for row in guaranteed for entry in row) or 1
    palette = LinearSegmentedColormap.from_list(
        "paired", ["#B04B17", "#EDF1F4", "#006F85"]
    )
    fig, axis = plt.subplots(figsize=(8.3, 5.0), layout="constrained")
    axis.imshow(
        guaranteed, cmap=palette, vmin=-magnitude, vmax=magnitude, aspect="auto"
    )
    for i, row in enumerate(bounds):
        for j, (lo, hi) in enumerate(row):
            ink = "white" if abs(guaranteed[i][j]) / magnitude > 0.62 else "#172C39"
            axis.text(
                j,
                i,
                f"{lo:+d} … {hi:+d}",
                color=ink,
                ha="center",
                va="center",
                fontsize=9,
            )
    axis.set_xticks(
        range(len(caps)), ["None" if c is None else f"{c / 1000:g}k" for c in caps]
    )
    axis.set_yticks(
        range(len(deadlines)), [str(t) if t is not None else "None" for t in deadlines]
    )
    axis.set(
        xlabel="Total provider tokens per card attempt", ylabel="Executor time cap (s)"
    )
    axis.set_title(
        "L6 minus L5 · joint-quality yield bounds", loc="left", weight="bold", pad=25
    )
    axis.text(
        0,
        1.015,
        f"Difference in qualifying cards across {report['assigned_per_arm']} paired tasks · gray includes zero",
        transform=axis.transAxes,
        fontsize=9,
        color="#486171",
    )
    axis.tick_params(length=0, pad=6)
    for spine in axis.spines.values():
        spine.set_visible(False)
    fig.savefig(output, dpi=210, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.table.read_bytes()), args.output)
