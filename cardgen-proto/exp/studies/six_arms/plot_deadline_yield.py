"""Plot technical successes observed at whole-second deadlines from the public table."""

import argparse
import json
from pathlib import Path


def draw(report, destination):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    rows = report["by_deadline"]
    seconds = [row["seconds"] for row in rows]
    fig, ax = plt.subplots(figsize=(8.6, 4.2), layout="constrained")
    styles = {
        "L1": ("#744098", "v"),
        "L2": ("#3c5f7e", "x"),
        "L3": ("#546e48", "+"),
        "L4": ("#76685e", "s"),
        "L5": ("#00796d", "o"),
        "L6": ("#b24f10", "D"),
    }
    for arm, (color, marker) in styles.items():
        values = [row["obtained"][arm] for row in rows]
        ax.plot(
            seconds,
            values,
            marker=marker,
            color=color,
            markersize=4,
            linewidth=1.5,
            fillstyle="none" if arm in {"L2", "L3", "L4"} else "full",
            label=f"{arm}  ({values[-1]})",
        )
    ax.set(
        xlabel="Executor deadline (seconds)",
        ylabel=f"Accepted cards (of {report['assigned_per_arm']})",
        xticks=list(range(0, seconds[-1] + 1, 2)),
        xlim=(-0.3, seconds[-1] + 0.3),
        ylim=(-4, max(row["obtained"]["L5"] for row in rows) + 15),
    )
    ax.grid(axis="y", color="#dee2e6", linewidth=0.7)
    ax.spines[["right", "top"]].set_visible(False)
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(1, 1),
        title="Arm (final count)",
        frameon=False,
    )
    fig.savefig(destination, dpi=180, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.table.read_bytes()), args.output)
