"""Background generation runs: runner, heartbeat and stale-run detection."""

import time
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from api.models import GenerationRun, Lesson, Semester, SemesterConstraint
from api.services.generation_runs import STALE_MESSAGE, active_run, start_run
from api.services.generator import ScheduleGenerator
from api.services.scheduling.errors import GenerationRunning

RESULT_KEYS = {
    "success",
    "created",
    "unassigned",
    "logs",
    "message",
    "issues",
    "mode",
    "metrics",
}


def seed_semester():
    call_command("seed_demo", "--size", "small", stdout=StringIO())
    return (
        Semester.objects.filter(name__startswith="Демо").order_by("id").first()
    )


def options(mode="greedy", seed=1, time_budget=10.0):
    return {"mode": mode, "seed": seed, "time_budget": time_budget}


def lesson_count(semester):
    return Lesson.objects.filter(study_plan__semester=semester).count()


@override_settings(GENERATION_RUNNER="inline")
class GenerationRunTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.semester = seed_semester()

    def test_greedy_run_finishes_with_result(self):
        run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.DONE)
        self.assertEqual(run.progress, 100)
        self.assertIsNone(run.created_by)
        self.assertLessEqual(RESULT_KEYS, set(run.result))
        self.assertEqual(
            run.result["created"] + run.result["unassigned"],
            lesson_count(self.semester),
        )
        self.assertIsNotNone(run.started_at)
        self.assertIsNotNone(run.finished_at)

    def test_optimise_run_reports_optimisation(self):
        run = start_run(
            self.semester, AnonymousUser(), options("optimise", time_budget=1)
        )

        self.assertEqual(run.status, GenerationRun.Status.DONE)
        self.assertEqual(run.result["mode"], "optimise")
        self.assertIn("optimisation", run.result)
        self.assertEqual(run.params, {"seed": 1, "time_budget": 1.0})

    def test_second_run_while_active_is_rejected(self):
        running = GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now(),
        )

        with self.assertRaises(GenerationRunning) as caught:
            start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(caught.exception.run["id"], running.id)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(GenerationRun.objects.count(), 1)

    def test_stale_running_run_is_expired(self):
        stale = GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now() - timedelta(seconds=61),
        )

        self.assertIsNone(active_run(self.semester.id))
        stale.refresh_from_db()
        self.assertEqual(stale.status, GenerationRun.Status.FAILED)
        self.assertEqual(stale.error, STALE_MESSAGE)
        self.assertIsNotNone(stale.finished_at)

    def test_recent_running_run_stays_active(self):
        fresh = GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now() - timedelta(seconds=30),
        )

        self.assertEqual(active_run(self.semester.id), fresh)
        fresh.refresh_from_db()
        self.assertEqual(fresh.status, GenerationRun.Status.RUNNING)

    def test_stale_queued_run_without_heartbeat_is_expired(self):
        queued = GenerationRun.objects.create(semester=self.semester)
        GenerationRun.objects.filter(pk=queued.pk).update(
            created_at=timezone.now() - timedelta(seconds=61)
        )

        self.assertIsNone(active_run(self.semester.id))
        queued.refresh_from_db()
        self.assertEqual(queued.status, GenerationRun.Status.FAILED)
        self.assertEqual(queued.error, STALE_MESSAGE)

    def test_unexpected_error_fails_run_and_keeps_lessons(self):
        before = lesson_count(self.semester)
        with mock.patch.object(
            ScheduleGenerator, "run", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs("api.services.generation_runs", "ERROR"):
                run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.FAILED)
        self.assertEqual(run.error, "Не вдалося згенерувати розклад")
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(lesson_count(self.semester), before)

    def test_invalid_constraint_fails_run_with_its_message(self):
        constraint = SemesterConstraint.objects.filter(
            semester=self.semester
        ).first()
        if constraint is None:
            constraint = SemesterConstraint.objects.create(
                semester=self.semester,
                group=self.semester.study_plans.exclude(group=None)
                .first()
                .group,
                configuration={"type": "day_off", "value": 1},
            )
        SemesterConstraint.objects.filter(pk=constraint.pk).update(
            configuration={"type": "bogus"}, is_active=True
        )

        run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.FAILED)
        self.assertIn(f"Обмеження №{constraint.pk}", run.error)
        self.assertIn("невідомий тип", run.error)


@override_settings(GENERATION_RUNNER="thread")
class GenerationRunThreadTests(TransactionTestCase):
    def test_thread_runner_finishes_run(self):
        semester = seed_semester()

        run = start_run(semester, AnonymousUser(), options())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            run = GenerationRun.objects.get(pk=run.pk)
            if run.status not in GenerationRun.ACTIVE:
                break
            time.sleep(0.1)

        self.assertEqual(run.status, GenerationRun.Status.DONE, run.error)
        self.assertEqual(run.progress, 100)
        self.assertEqual(
            run.result["created"] + run.result["unassigned"],
            lesson_count(semester),
        )
