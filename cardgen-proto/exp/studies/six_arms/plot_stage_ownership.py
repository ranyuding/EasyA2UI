"""Plot the six experimental arms from the public, receipt-checked timing table."""

import argparse
import json
from pathlib import Path

STAGES = (
    ("content", "Select content"),
    ("structure", "Choose layout tree"),
    ("geometry", "Compute geometry"),
    ("theme", "Apply theme"),
    ("emit", "Emit A2UI"),
)


def draw(report, output):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import Rectangle

    arms = ("L1", "L2", "L3", "L4", "L5", "L6")
    model_colors = ("#e5edf8", "#213f6d")
    program_colors = ("#dceee6", "#20563e")
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    fig.subplots_adjust(left=0.18, right=0.98, bottom=0.13, top=0.86)
    ax.set_xlim(0, len(arms))
    ax.set_ylim(5.07, -0.5)
    ax.axis("off")
    fig.text(
        0.025,
        0.94,
        "Model and program roles in card generation",
        fontsize=15,
        weight="bold",
    )
    for i, (_, label) in enumerate(STAGES):
        ax.text(-0.10, i + 0.5, label, ha="right", va="center", fontsize=9.6)

    def cell(column, row, height, label, detail, colors):
        fill, ink = colors
        ax.add_patch(
            Rectangle(
                (column + 0.025, row + 0.025),
                0.95,
                height - 0.05,
                facecolor=fill,
                edgecolor="none",
            )
        )
        center = row + height / 2
        ax.text(
            column + 0.5,
            center - 0.13,
            label,
            ha="center",
            va="center",
            fontsize=10,
            weight="bold",
            color=ink,
        )
        ax.text(
            column + 0.5,
            center + (0.27 if height > 1 else 0.16),
            detail,
            ha="center",
            va="center",
            fontsize=8.5,
            color=ink,
        )

    for column, arm in enumerate(arms):
        ax.text(
            column + 0.5,
            -0.22,
            arm,
            ha="center",
            va="center",
            fontsize=12,
            weight="bold",
        )
        stages = report["by_arm"][arm]["stages"]
        if arm == "L1":
            one_shot = stages["one_shot"]
            n = one_shot["attempted"]
            if set(stages) != {"one_shot"} or one_shot["owners"] != {"one_shot": n}:
                raise ValueError("L1 is not recorded as one whole-card generation")
            cell(
                column,
                0,
                len(STAGES),
                "Model\nWhole card",
                f"{n} tasks",
                model_colors,
            )
            continue
        for row, (stage, _) in enumerate(STAGES):
            entry = stages[stage]
            (owner,) = entry["owners"]
            kind = owner.split("_", 1)[0]
            if entry["owners"][owner] != entry["attempted"] or kind not in {
                "model",
                "program",
            }:
                raise ValueError(f"Inconsistent stage ownership: {arm}/{stage}")
            cell(
                column,
                row,
                1,
                kind.title(),
                f"{entry['attempted']} tasks",
                model_colors if kind == "model" else program_colors,
            )

    fig.text(
        0.025,
        0.038,
        f"{report['tasks']} requests per arm. Counts show tasks that reached each stage, including attempts that failed there.",
        fontsize=9,
        color="#394754",
    )
    fig.savefig(output, dpi=220, metadata={"Software": "EasyA2UI formal experiment"})
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_timing", type=Path)
    parser.add_argument("figure", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.public_timing.read_bytes()), args.figure)
