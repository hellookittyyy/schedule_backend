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

DEMO_ARGS = ("--sizes", "small", "--seeds", "1", "--budget", "0.5", "--skip-tenure")


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


class RunExperimentTests(TestCase):
    def test_writes_runs_and_summary_but_no_tenure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out = StringIO()
            call_command("run_experiment", *DEMO_ARGS, "--out", tmpdir, stdout=out)

            runs = read_csv(Path(tmpdir) / "runs.csv")
            self.assertEqual(runs[0], RUNS_HEADER)
            self.assertEqual(len(runs) - 1, 6)

            summary = read_csv(Path(tmpdir) / "summary.csv")
            self.assertIn("time_stops", summary[0])
            self.assertFalse((Path(tmpdir) / "tenure.csv").exists())

            text = out.getvalue()
            self.assertIn("small seed 1: done", text)
            self.assertIn("CSV: ", text)

    def test_database_counts_are_unchanged(self):
        def counts():
            return (
                Semester.objects.count(),
                StudyPlan.objects.count(),
                Lesson.objects.count(),
                Teacher.objects.count(),
            )

        before = counts()
        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment", *DEMO_ARGS, "--out", tmpdir, stdout=StringIO()
            )
        self.assertEqual(counts(), before)

    def test_existing_demo_data_survives(self):
        call_command("seed_demo", "--size", "small", stdout=StringIO())
        semester_id = Semester.objects.get(name__startswith="Демо").id

        with tempfile.TemporaryDirectory() as tmpdir:
            call_command(
                "run_experiment", *DEMO_ARGS, "--out", tmpdir, stdout=StringIO()
            )

        self.assertTrue(Semester.objects.filter(id=semester_id).exists())
