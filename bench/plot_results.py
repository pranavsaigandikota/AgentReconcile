"""Render a static benchmark figure from the recorded closed-loop summary."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("bench/results/closed-loop/summary.json"))
    parser.add_argument("--output", type=Path, default=Path("bench/results/closed-loop/comparison.png"))
    args = parser.parse_args()
    summary = json.loads(args.input.read_text(encoding="utf-8"))
    names = ["No validation", "TTL refresh", "Full rerun", "Validated replay", "Fixed repair", "Joint strategy"]
    rows = list(summary["strategies"].values())
    colors = ["#7b8da6", "#7b8da6", "#516886", "#516886", "#197b70", "#197b70"]
    total = summary["conditions_per_strategy"]
    figures = [
        ([row["correct_fresh_on_time"] for row in rows], f"Correct, fresh, on time (of {total})", total + 15),
        ([row["modeled_compute_ms_per_success"] for row in rows], "Modeled inference ms per success", None),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4), layout="constrained", sharey=True)
    fig.suptitle("AgentReconcile closed-loop simulation", fontsize=16, fontweight="bold", x=0.02, ha="left")
    for axis, (values, title, limit) in zip(axes, figures, strict=True):
        bars = axis.barh(names, [value or 0 for value in values], color=colors, height=.57)
        axis.bar_label(bars, labels=["—" if value is None else f"{value:g}" for value in values], padding=5)
        axis.set_title(title, fontsize=12, loc="left", pad=12)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.grid(axis="x", color="#dae0e7", linewidth=.7)
        axis.set_axisbelow(True)
        axis.tick_params(axis="y", length=0)
        axis.set_xlim(0, limit or max((v or 0 for v in values), default=0) * 1.2 + 1)
    axes[0].invert_yaxis()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=170, facecolor="white")


if __name__ == "__main__":
    main()
