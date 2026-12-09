import csv
import statistics
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.management.demo_curriculum import PREFIX
from api.models import Semester
from api.services.scheduling.django_adapter import build_snapshot
from api.services.scheduling.experiment import MODES, VARIANTS, make_variant, measure

RUN_FIELDS = (
    "mode",
    "seed",
    "lessons",
    "placed",
    "unassigned",
    "placed_pct",
    "group_gaps",
    "teacher_gaps",
    "day_load",
    "late",
    "unwanted",
    "total",
    "seconds",
    "iterations",
    "stopped_by",
)

TENURES = (0, 5, 10, 20, 40)

SUMMARY_HEADER = (
    "size",
    "variant",
    "mode",
    "placed_pct_mean",
    "placed_pct_std",
    "total_mean",
    "total_std",
    "group_gaps_mean",
    "group_gaps_std",
    "teacher_gaps_mean",
    "teacher_gaps_std",
    "seconds_mean",
    "seconds_std",
    "time_stops",
)


class Command(BaseCommand):
    help = "Міряє greedy і tabu на демо-даних та їх tight-варіантах і пише CSV."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sizes",
            default="small,medium",
            help="Розміри демо-даних через кому: small,medium,large.",
        )
        parser.add_argument(
            "--seeds",
            type=int,
            default=5,
            help="Скільки сідів перевірити (сід від 1 до N).",
        )
        parser.add_argument(
            "--budget",
            type=float,
            default=10,
            help="Ліміт часу одного tabu-запуску в секундах.",
        )
        parser.add_argument(
            "--room-ratio",
            type=float,
            default=0.6,
            help="Частка аудиторій, що лишається у tight-rooms.",
        )
        parser.add_argument(
            "--max-period",
            type=int,
            default=4,
            help="Остання пара, що лишається у tight-slots.",
        )
        parser.add_argument(
            "--out",
            required=True,
            help="Каталог для CSV-файлів (створюється за потреби).",
        )
        parser.add_argument(
            "--skip-tenure",
            action="store_true",
            help="Не запускати перебір довжини табу-списку.",
        )

    def handle(self, *args, **options):
        sizes = [item.strip() for item in options["sizes"].split(",") if item.strip()]
        if not sizes:
            raise CommandError("Порожній список розмірів.")
        if options["seeds"] < 1:
            raise CommandError("Кількість сідів має бути не менше 1.")

        budget = options["budget"]
        room_ratio = options["room_ratio"]
        max_period = options["max_period"]
        skip_tenure = options["skip_tenure"]
        out_dir = Path(options["out"])
        out_dir.mkdir(parents=True, exist_ok=True)

        runs_path = out_dir / "runs.csv"
        history_path = out_dir / "history.csv"
        paths = [runs_path, history_path]
        run_rows = []
        kept_snapshot = None

        with runs_path.open("w", encoding="utf-8-sig", newline="") as runs_file, (
            history_path.open("w", encoding="utf-8-sig", newline="")
        ) as history_file:
            runs_writer = csv.writer(runs_file)
            history_writer = csv.writer(history_file)
            runs_writer.writerow(["size", "variant", *RUN_FIELDS])
            history_writer.writerow(["size", "variant", "seed", "iteration", "best_total"])

            for size in sizes:
                for seed in range(1, options["seeds"] + 1):
                    with transaction.atomic():
                        call_command(
                            "seed_demo",
                            "--reset",
                            "--size",
                            size,
                            "--seed",
                            str(seed),
                            stdout=StringIO(),
                        )
                        semester = (
                            Semester.objects.filter(name__startswith=PREFIX)
                            .order_by("-id")
                            .first()
                        )
                        if semester is None:
                            raise CommandError(
                                f"Демо-семестр для {size} seed {seed} не створено."
                            )
                        snapshot = build_snapshot(semester)
                        transaction.set_rollback(True)

                    if size == sizes[0] and seed == 1:
                        kept_snapshot = snapshot

                    for variant in VARIANTS:
                        snap = make_variant(
                            snapshot,
                            variant,
                            room_ratio=room_ratio,
                            max_period=max_period,
                        )
                        for mode in MODES:
                            row = measure(snap, mode, seed, budget)
                            history = row.pop("history")
                            runs_writer.writerow(
                                [size, variant, *[row[field] for field in RUN_FIELDS]]
                            )
                            run_rows.append({"size": size, "variant": variant, **row})
                            if mode == "tabu":
                                for index, value in enumerate(history, start=1):
                                    if index % 10 == 0 or index == len(history):
                                        history_writer.writerow(
                                            [size, variant, seed, index, value]
                                        )
                    self.stdout.write(f"{size} seed {seed}: done")

            if not skip_tenure:
                tenure_path = out_dir / "tenure.csv"
                with tenure_path.open(
                    "w", encoding="utf-8-sig", newline=""
                ) as tenure_file:
                    tenure_writer = csv.writer(tenure_file)
                    tenure_writer.writerow(
                        ["tenure", "total", "iterations", "stopped_by", "seconds"]
                    )
                    for tenure in TENURES:
                        row = measure(
                            kept_snapshot, "tabu", 1, budget, tenure=tenure
                        )
                        tenure_writer.writerow(
                            [
                                tenure,
                                row["total"],
                                row["iterations"],
                                row["stopped_by"],
                                row["seconds"],
                            ]
                        )
                        self.stdout.write(f"tenure {tenure}: done")
                paths.append(tenure_path)

        summary_path = out_dir / "summary.csv"
        summary_rows = self._summarise(run_rows)
        with summary_path.open(
            "w", encoding="utf-8-sig", newline=""
        ) as summary_file:
            summary_writer = csv.writer(summary_file)
            summary_writer.writerow(SUMMARY_HEADER)
            for item in summary_rows:
                summary_writer.writerow([item[field] for field in SUMMARY_HEADER])
        paths.append(summary_path)

        self._print_summary(summary_rows)

        for path in paths:
            self.stdout.write(f"CSV: {path.resolve()}")

    def _summarise(self, run_rows):
        groups = {}
        for row in run_rows:
            key = (row["size"], row["variant"], row["mode"])
            groups.setdefault(key, []).append(row)

        summary_rows = []
        for (size, variant, mode), rows in groups.items():
            placed = [row["placed_pct"] for row in rows]
            total = [row["total"] for row in rows]
            group_gaps = [row["group_gaps"] for row in rows]
            teacher_gaps = [row["teacher_gaps"] for row in rows]
            seconds = [row["seconds"] for row in rows]
            summary_rows.append(
                {
                    "size": size,
                    "variant": variant,
                    "mode": mode,
                    "placed_pct_mean": round(statistics.mean(placed), 2),
                    "placed_pct_std": round(statistics.pstdev(placed), 2),
                    "total_mean": round(statistics.mean(total), 2),
                    "total_std": round(statistics.pstdev(total), 2),
                    "group_gaps_mean": round(statistics.mean(group_gaps), 2),
                    "group_gaps_std": round(statistics.pstdev(group_gaps), 2),
                    "teacher_gaps_mean": round(statistics.mean(teacher_gaps), 2),
                    "teacher_gaps_std": round(statistics.pstdev(teacher_gaps), 2),
                    "seconds_mean": round(statistics.mean(seconds), 3),
                    "seconds_std": round(statistics.pstdev(seconds), 3),
                    "time_stops": sum(
                        1 for row in rows if row["stopped_by"] == "time"
                    ),
                }
            )
        return summary_rows

    def _print_summary(self, summary_rows):
        self.stdout.write(
            f"{'size':<8}{'variant':<13}{'mode':<8}"
            f"{'placed_pct':>12}{'total':>22}{'gaps':>23}"
            f"{'time':>18}{'stops':>7}"
        )
        for item in summary_rows:
            self.stdout.write(
                f"{item['size']:<8}{item['variant']:<13}{item['mode']:<8}"
                f"{item['placed_pct_mean']:>10.2f}%  "
                f"total {item['total_mean']:>10.2f} +- {item['total_std']:<8.2f}"
                f"gaps {item['group_gaps_mean']:>8.2f}/{item['teacher_gaps_mean']:<8.2f}"
                f"time {item['seconds_mean']:>7.3f} s  "
                f"stops {item['time_stops']}"
            )
