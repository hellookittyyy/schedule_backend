import csv
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from api.models import Lesson, Semester, StudyPlan, Teacher

RUNS_HEADER = [
    "size",
    "variant",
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
]

HISTORY_HEADER = ["size", "variant", "seed", "iteration", "best_total"]
TENURE_HEADER = ["tenure", "total", "iterations", "stopped_by", "seconds"]
STOP_REASONS = {"iterations", "stale", "time", "nothing_to_move"}

DEMO_ARGS = ("--sizes", "small", "--seeds", "1", "--budget", "0.5", "--skip-tenure")


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def read_dicts(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


class RunExperimentTests(TestCase):
    def test_writes_runs_and_summary_but_no_tenure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment",
                *DEMO_ARGS,
                "--out",
                tmpdir,
                stdout=StringIO(),
            )

            runs = read_csv(Path(tmpdir) / "runs.csv")
            self.assertEqual(runs[0], RUNS_HEADER)
            self.assertEqual(len(runs) - 1, 6)

            summary = read_csv(Path(tmpdir) / "summary.csv")
            self.assertIn("time_stops", summary[0])
            self.assertFalse((Path(tmpdir) / "tenure.csv").exists())

    def test_database_counts_are_unchanged(self):
        call_command("seed_demo", "--size", "small", stdout=StringIO())

        def counts():
            return (
                Semester.objects.count(),
                StudyPlan.objects.count(),
                Lesson.objects.count(),
                Teacher.objects.count(),
            )

        before = counts()
        self.assertGreater(before[1], 0)
        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment", *DEMO_ARGS, "--out", tmpdir, stdout=StringIO()
            )
        self.assertEqual(counts(), before)

    def test_existing_demo_data_survives(self):
        call_command(
            "seed_demo", "--size", "medium", "--seed", "7", stdout=StringIO()
        )
        semester_id = Semester.objects.get(name__startswith="Демо").id
        plans_before = StudyPlan.objects.filter(semester_id=semester_id).count()
        self.assertGreater(plans_before, 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment",
                "--sizes",
                "small",
                "--seeds",
                "1",
                "--budget",
                "0.2",
                "--skip-tenure",
                "--out",
                tmpdir,
                stdout=StringIO(),
            )

        self.assertTrue(Semester.objects.filter(id=semester_id).exists())
        self.assertEqual(
            StudyPlan.objects.filter(semester_id=semester_id).count(), plans_before
        )
        self.assertEqual(Semester.objects.filter(name__startswith="Демо").count(), 1)

    def test_writes_history_and_tenure_contract(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment",
                "--sizes",
                "small",
                "--seeds",
                "1",
                "--budget",
                "0.2",
                "--out",
                tmpdir,
                stdout=StringIO(),
            )

            tenure_header, tenure_rows = read_dicts(Path(tmpdir) / "tenure.csv")
            self.assertEqual(tenure_header, TENURE_HEADER)
            self.assertEqual(
                [row["tenure"] for row in tenure_rows],
                ["0", "5", "10", "20", "40"],
            )
            for row in tenure_rows:
                self.assertIn(row["stopped_by"], STOP_REASONS)

            history_header, history_rows = read_dicts(Path(tmpdir) / "history.csv")
            self.assertEqual(history_header, HISTORY_HEADER)

            runs_header, runs = read_dicts(Path(tmpdir) / "runs.csv")
            self.assertEqual(runs_header, RUNS_HEADER)

            iterations = {
                (row["variant"], row["seed"]): int(row["iterations"])
                for row in runs
                if row["mode"] == "tabu"
            }
            self.assertTrue(any(count > 0 for count in iterations.values()))

            indices = {}
            for row in history_rows:
                key = (row["variant"], row["seed"])
                indices.setdefault(key, []).append(int(row["iteration"]))

            for key, count in iterations.items():
                if count == 0:
                    continue
                self.assertIn(key, indices)
                run_indices = indices[key]
                self.assertEqual(run_indices, sorted(run_indices))
                self.assertEqual(len(set(run_indices)), len(run_indices))
                self.assertEqual(run_indices[-1], count)
                for index in run_indices[:-1]:
                    self.assertEqual(index % 10, 0)
                self.assertEqual(
                    len(run_indices), count // 10 + (1 if count % 10 else 0)
                )
