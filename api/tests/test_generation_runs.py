"""Background generation runs: runner, heartbeat and stale-run detection."""

import threading
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.db import OperationalError
from django.db.models import QuerySet
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from api.models import (
    GenerationRun,
    Lesson,
    ScheduleVersion,
    Semester,
    SemesterConstraint,
)
from api.services.generation_runs import STALE_MESSAGE, active_run, start_run
from api.services.generator import ScheduleGenerator
from api.services.scheduling.errors import GenerationRunning

User = get_user_model()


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

    def expire_then(self, call_report):
        """Fake ScheduleGenerator.run: expire the run, then go on."""

        def fake_run(generator, mode, seed, time_budget, report=None):
            GenerationRun.objects.filter(
                semester_id=generator.semester_id
            ).update(status=GenerationRun.Status.FAILED, error=STALE_MESSAGE)
            if call_report:
                report("placement", 10)
                Lesson.objects.filter(
                    study_plan__semester=self.semester
                ).delete()
            return {"success": True}

        return mock.patch.object(
            ScheduleGenerator, "run", autospec=True, side_effect=fake_run
        )

    def test_expired_run_stops_at_next_progress_report(self):
        before = lesson_count(self.semester)
        with self.expire_then(call_report=True):
            run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.FAILED)
        self.assertEqual(run.error, STALE_MESSAGE)
        self.assertIsNone(run.result)
        self.assertEqual(lesson_count(self.semester), before)

    def test_done_is_not_written_to_expired_run(self):
        with self.expire_then(call_report=False):
            run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.FAILED)
        self.assertEqual(run.error, STALE_MESSAGE)
        self.assertIsNone(run.result)

    def lesson_rows(self):
        return sorted(
            Lesson.objects.filter(study_plan__semester=self.semester)
            .values_list("study_plan_id", "time_slot_id", "room_id")
        )

    def test_run_expired_at_saving_stage_keeps_lessons(self):
        real_run = ScheduleGenerator.run
        for mode, budget in (("greedy", 10.0), ("optimise", 1)):
            with self.subTest(mode=mode):
                GenerationRun.objects.all().delete()
                before = self.lesson_rows()

                def wrapped_run(generator, m, seed, tb, report=None):
                    fired = []

                    def wrapped_report(stage, percent):
                        if stage == "saving" and not fired:
                            fired.append(1)
                            GenerationRun.objects.filter(
                                semester_id=generator.semester_id
                            ).update(
                                status=GenerationRun.Status.FAILED,
                                error=STALE_MESSAGE,
                            )
                        report(stage, percent)

                    return real_run(generator, m, seed, tb, wrapped_report)

                with mock.patch.object(
                    ScheduleGenerator,
                    "run",
                    autospec=True,
                    side_effect=wrapped_run,
                ):
                    run = start_run(
                        self.semester, AnonymousUser(), options(mode, 1, budget)
                    )

                self.assertEqual(run.status, GenerationRun.Status.FAILED)
                self.assertEqual(run.error, STALE_MESSAGE)
                self.assertEqual(self.lesson_rows(), before)

    def test_saving_progress_write_error_fails_run_and_keeps_lessons(self):
        real_update = QuerySet.update
        before = self.lesson_rows()

        def flaky_update(queryset, **fields):
            if fields.get("stage") == "saving" and fields.get("progress") == 90:
                raise OperationalError("database is locked")
            return real_update(queryset, **fields)

        with (
            mock.patch.object(QuerySet, "update", flaky_update),
            self.assertLogs("api.services.generation_runs", "ERROR"),
        ):
            run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.FAILED)
        self.assertEqual(run.error, "Не вдалося згенерувати розклад")
        self.assertEqual(self.lesson_rows(), before)

    def test_final_write_is_retried_after_error(self):
        real_update = QuerySet.update
        calls = {"done": 0}

        def flaky_update(queryset, **fields):
            if fields.get("status") == GenerationRun.Status.DONE:
                calls["done"] += 1
                if calls["done"] == 1:
                    raise OperationalError("database is locked")
            return real_update(queryset, **fields)

        with (
            mock.patch.object(QuerySet, "update", flaky_update),
            mock.patch("api.services.generation_runs.time.sleep") as sleep,
            self.assertLogs("api.services.generation_runs", "ERROR"),
        ):
            run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(calls["done"], 2)
        sleep.assert_called_once_with(1)
        self.assertEqual(run.status, GenerationRun.Status.DONE)

    def test_run_creates_one_version_with_its_metrics(self):
        run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.DONE)
        versions = ScheduleVersion.objects.filter(semester=self.semester)
        self.assertEqual(versions.count(), 1)
        version = versions.get()
        self.assertEqual(version.run_id, run.id)
        self.assertEqual(version.source, "generation")
        self.assertEqual(version.mode, "greedy")
        self.assertEqual(version.seed, 1)
        self.assertEqual(version.metrics, run.result["metrics"])
        self.assertTrue(version.lessons)
        self.assertEqual(
            len(version.lessons),
            Lesson.objects.filter(study_plan__semester=self.semester).count(),
        )
        self.assertEqual(
            run.result["version"], {"id": version.id, "number": version.number}
        )
        self.assertEqual(version.number, 1)
        self.assertFalse(version.is_published)

    def test_version_failure_keeps_run_done(self):
        with (
            mock.patch(
                "api.services.generation_runs.create_version",
                side_effect=RuntimeError("boom"),
            ),
            self.assertLogs("api.services.generation_runs", "ERROR"),
        ):
            run = start_run(self.semester, AnonymousUser(), options())

        self.assertEqual(run.status, GenerationRun.Status.DONE)
        self.assertNotIn("version", run.result)
        self.assertLessEqual(RESULT_KEYS, set(run.result))
        self.assertEqual(
            ScheduleVersion.objects.filter(semester=self.semester).count(), 0
        )
        self.assertEqual(
            run.result["created"] + run.result["unassigned"],
            lesson_count(self.semester),
        )


@override_settings(GENERATION_RUNNER="thread")
class GenerationRunThreadTests(TransactionTestCase):
    def test_thread_runner_finishes_run(self):
        semester = seed_semester()

        run = start_run(semester, AnonymousUser(), options())
        # Wait for the worker instead of polling the table: the test database is
        # in-memory SQLite with a shared cache, where a read from this thread makes
        # the worker's write fail at once ("database table is locked").
        worker = next(
            t for t in threading.enumerate() if t.name == f"generation-run-{run.pk}"
        )
        worker.join(timeout=30)
        self.assertFalse(worker.is_alive(), "runner thread still busy after 30 s")
        run.refresh_from_db()

        self.assertEqual(run.status, GenerationRun.Status.DONE, run.error)
        self.assertEqual(run.progress, 100)
        self.assertEqual(
            run.result["created"] + run.result["unassigned"],
            lesson_count(semester),
        )


@override_settings(GENERATION_RUNNER="inline")
class GenerationRunApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.semester = seed_semester()
        cls.staff = User.objects.create_user("gen_staff", password="pw", is_staff=True)
        cls.plain = User.objects.create_user("gen_plain", password="pw")

    def active_row(self):
        return GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now(),
        )

    def test_staff_creates_run_and_reads_it(self):
        self.client.force_authenticate(self.staff)

        response = self.client.post(
            "/api/generation_runs/",
            {"semester_id": self.semester.id, **options()},
            format="json",
        )

        self.assertEqual(response.status_code, 202)
        detail = self.client.get(f"/api/generation_runs/{response.data['id']}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["status"], "done")

    def test_anonymous_and_non_staff_are_refused(self):
        run = self.active_row()
        urls = [
            ("post", "/api/generation_runs/"),
            ("get", "/api/generation_runs/"),
            ("get", f"/api/generation_runs/{run.id}/"),
        ]
        for user, expected in ((None, 401), (self.plain, 403)):
            self.client.force_authenticate(user)
            for method, url in urls:
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, expected, (user, method, url))

    def test_bad_input_errors(self):
        self.client.force_authenticate(self.staff)

        missing = self.client.post("/api/generation_runs/", {}, format="json")
        unknown = self.client.post(
            "/api/generation_runs/", {"semester_id": 999999}, format="json"
        )
        bad_mode = self.client.post(
            "/api/generation_runs/",
            {"semester_id": self.semester.id, "mode": "fast"},
            format="json",
        )

        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.data["code"], "semester_required")
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.data["code"], "not_found")
        self.assertEqual(bad_mode.status_code, 400)
        self.assertEqual(bad_mode.data["code"], "invalid_options")

    def test_post_while_active_returns_409(self):
        active = self.active_row()
        self.client.force_authenticate(self.staff)

        response = self.client.post(
            "/api/generation_runs/", {"semester_id": self.semester.id}, format="json"
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "generation_running")
        self.assertEqual(response.data["run"]["id"], active.id)

    def test_list_active_filter(self):
        self.client.force_authenticate(self.staff)
        url = f"/api/generation_runs/?semester={self.semester.id}&active=true"
        self.assertEqual(self.client.get(url).data, [])

        active = self.active_row()
        data = self.client.get(url).data

        self.assertEqual([item["id"] for item in data], [active.id])

    def test_old_route_guarded_by_active_run(self):
        self.client.force_authenticate(self.staff)
        body = {"semester_id": self.semester.id}
        active = self.active_row()

        blocked = self.client.post("/api/generate-schedule/", body, format="json")
        active.delete()
        allowed = self.client.post("/api/generate-schedule/", body, format="json")

        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.data["code"], "generation_running")
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("success", allowed.data)
        self.assertIn("mode", allowed.data)
        self.assertIn("metrics", allowed.data)
