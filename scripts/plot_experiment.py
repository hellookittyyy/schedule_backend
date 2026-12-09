"""Plot the CSVs written by the ``run_experiment`` management command.

Usage::

    py scripts/plot_experiment.py <out dir>

Reads ``runs.csv`` (required), ``history.csv`` and ``tenure.csv`` (optional)
from ``<out dir>`` and writes PNG charts next to them.  Standard library plus
``matplotlib`` only: no Django or project imports.
"""

import csv
import os
import statistics
import sys

VARIANTS = ("base", "tight-rooms", "tight-slots")
MODES = (("greedy", "жадібний"), ("tabu", "табу"))
DPI = 150


def fail(message):
    print(message, file=sys.stderr)
    return 2


def read_rows(path):
    """Return the CSV rows as dicts, tolerating the UTF-8 BOM."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def ordered_variants(rows):
    present = {row["variant"] for row in rows}
    ordered = [variant for variant in VARIANTS if variant in present]
    ordered.extend(
        row["variant"] for row in rows
        if row["variant"] not in ordered
    )
    return list(dict.fromkeys(ordered))


def collect_sets(rows):
    """Group metric values by (size, variant, mode), preserving row order."""
    sizes, data = [], {}
    for row in rows:
        size = row["size"]
        if size not in sizes:
            sizes.append(size)
        key = (size, row["variant"], row["mode"])
        data.setdefault(key, []).append(row)
    return sizes, data


def mean_and_std(rows, metric):
    values = [float(row[metric]) for row in rows]
    return statistics.mean(values), statistics.pstdev(values)


def plot_grouped_bars(rows, metric, title, ylabel, path, plt):
    """Grouped bars per (size, variant) with one bar per mode, error = std."""
    sizes, data = collect_sets(rows)
    variants = ordered_variants(rows)
    pairs = [
        (size, variant)
        for size in sizes
        for variant in variants
        if any(key[:2] == (size, variant) for key in data)
    ]
    if not pairs:
        return None

    figure, axes = plt.subplots(figsize=(max(8, 2.2 * len(pairs)), 5))
    positions = list(range(len(pairs)))
    width = 0.38
    for offset, (mode, label) in zip((-width / 2, width / 2), MODES):
        xs, heights, errors = [], [], []
        for position, pair in zip(positions, pairs):
            mode_rows = data.get((*pair, mode))
            if not mode_rows:
                continue
            mean, std = mean_and_std(mode_rows, metric)
            xs.append(position + offset)
            heights.append(mean)
            errors.append(std)
        if xs:
            axes.bar(xs, heights, width, yerr=errors, capsize=3, label=label)

    axes.set_title(title)
    axes.set_ylabel(ylabel)
    axes.set_xticks(positions)
    axes.set_xticklabels(
        [f"{size} / {variant}" for size, variant in pairs], rotation=45, ha="right"
    )
    axes.legend()
    figure.tight_layout()
    figure.savefig(path, dpi=DPI)
    plt.close(figure)
    return path


def plot_history(rows, out_dir, plt):
    """One chart per (size, variant): best total over iterations per seed."""
    groups = {}
    for row in rows:
        key = (row["size"], row["variant"])
        series = groups.setdefault(key, {})
        series.setdefault(row["seed"], []).append(
            (int(row["iteration"]), float(row["best_total"]))
        )

    written = []
    for (size, variant), series in groups.items():
        figure, axes = plt.subplots(figsize=(8, 5))
        for seed, points in series.items():
            points.sort()
            axes.plot(
                [point[0] for point in points],
                [point[1] for point in points],
                marker="o",
                markersize=3,
                linewidth=1,
                label=f"насіння {seed}",
            )
        axes.set_title("Кращий штраф за ітераціями")
        axes.set_xlabel("Ітерація")
        axes.set_ylabel("Штраф")
        axes.legend()
        figure.tight_layout()
        path = os.path.join(out_dir, f"history_{size}_{variant}.png")
        figure.savefig(path, dpi=DPI)
        plt.close(figure)
        written.append(path)
    return written


def plot_tenure(rows, path, plt):
    points = sorted(
        ((float(row["tenure"]), float(row["total"])) for row in rows),
        key=lambda point: point[0],
    )
    if not points:
        return None

    figure, axes = plt.subplots(figsize=(7, 5))
    axes.plot(
        [point[0] for point in points],
        [point[1] for point in points],
        marker="o",
        linewidth=1,
    )
    axes.set_title("Штраф за довжини табу-списку")
    axes.set_xlabel("Довжина табу-списку")
    axes.set_ylabel("Штраф")
    figure.tight_layout()
    figure.savefig(path, dpi=DPI)
    plt.close(figure)
    return path


def main(argv):
    try:
        import matplotlib
    except ImportError:
        return fail(
            "Помилка: модуль matplotlib не встановлено. "
            "Виконайте: pip install matplotlib"
        )

    if len(argv) != 2:
        return fail("Використання: py scripts/plot_experiment.py <тека з CSV>")

    out_dir = argv[1]
    if not os.path.isdir(out_dir):
        return fail(f"Помилка: тека не знайдена: {out_dir}")

    runs_path = os.path.join(out_dir, "runs.csv")
    if not os.path.isfile(runs_path):
        return fail(f"Помилка: не знайдено файл {runs_path}")

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    runs = read_rows(runs_path)
    if not runs:
        return fail(f"Помилка: {runs_path} порожній")

    written = [
        plot_grouped_bars(
            runs, "total", "Штраф за набором", "Штраф",
            os.path.join(out_dir, "penalty_by_set.png"), plt,
        ),
        plot_grouped_bars(
            runs, "placed_pct", "Розміщено за набором", "Розміщено, %",
            os.path.join(out_dir, "placed_by_set.png"), plt,
        ),
    ]

    history_path = os.path.join(out_dir, "history.csv")
    if os.path.isfile(history_path):
        history = read_rows(history_path)
        if history:
            written.extend(plot_history(history, out_dir, plt))

    tenure_path = os.path.join(out_dir, "tenure.csv")
    if os.path.isfile(tenure_path):
        tenure = read_rows(tenure_path)
        if tenure:
            written.append(plot_tenure(tenure, os.path.join(out_dir, "tenure.png"), plt))

    for path in written:
        if path:
            print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
