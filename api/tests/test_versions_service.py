"""Tests for the version service."""

from collections import Counter
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from api.models import (
    GenerationRun,
    Lesson,
    PublishedLesson,
    Room,
    RoomType,
    ScheduleVersion,
    Semester,
    SemesterConstraint,
    StudyPlan,
    Teacher,
    TimeSlot,
)
from api.services.generator import ScheduleGenerator
from api.services.scheduling.errors import GenerationRunning
from api.services.versions import (
    compare,
    create_version,
    current_metrics,
    publish,
    restore,
    snapshot_rows,
)


def seed_semester():
    call_command("seed_demo", "--size", "small", stdout=StringIO())
    return Semester.objects.filter(name__startswith="Демо").order_by("id").first()


class VersionServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.semester = seed_semester()
        ScheduleGenerator(cls.semester.id).generate()

    def test_create_version_numbers_and_fields(self):
        run = GenerationRun.objects.create(
            semester=self.semester, status=GenerationRun.Status.DONE
        )
        first = create_version(self.semester, source="manual", comment="перша")
        second = create_version(
            self.semester,
            source="manual",
            comment="друга",
            run=run,
            mode="greedy",
            seed=7,
        )

        self.assertEqual(first.number, 1)
        self.assertEqual(second.number, 2)
        self.assertEqual(first.source, "manual")
        self.assertEqual(second.comment, "друга")
        self.assertEqual(second.run_id, run.id)
        self.assertEqual(second.mode, "greedy")
        self.assertEqual(second.seed, 7)
        self.assertEqual(second.lessons, snapshot_rows(self.semester))
        self.assertIsInstance(second.metrics, dict)
        self.assertTrue(second.metrics)
        self.assertIn("total", second.metrics)

    def test_publish_copies_rows_and_flips_flags(self):
        first = create_version(self.semester, source="manual")
        second = create_version(self.semester, source="manual")

        result = publish(first)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["room_cleared"], 0)
        self.assertEqual(result["published"], len(first.lessons))
        first.refresh_from_db()
        self.assertTrue(first.is_published)
        self.assertIsNotNone(first.published_at)

        publish(second)
        second.refresh_from_db()
        self.assertTrue(second.is_published)
        self.assertEqual(
            ScheduleVersion.objects.filter(
                semester=self.semester, is_published=True
            ).count(),
            1,
        )
        copies = PublishedLesson.objects.filter(semester=self.semester)
        self.assertEqual(copies.count(), len(second.lessons))
        self.assertTrue(all(row.version_id == second.id for row in copies))

    def test_publish_skips_deleted_plan(self):
        template = StudyPlan.objects.filter(
            semester=self.semester, group__isnull=False
        ).first()
        teacher = Teacher.objects.create(name="Тест версій викладач")
        plan = StudyPlan.objects.create(
            semester=self.semester,
            group=template.group,
            subject=template.subject,
            teacher=teacher,
            class_type=template.class_type,
            required_room_type=template.required_room_type,
            duration=1,
            amount=1,
        )
        Lesson.objects.create(study_plan=plan)
        version = create_version(self.semester, source="manual")
        row_count = len(version.lessons)
        StudyPlan.objects.filter(pk=plan.pk).delete()

        result = publish(version)

        self.assertEqual(result["skipped"], 1)
        self.assertEqual(
            PublishedLesson.objects.filter(semester=self.semester).count(),
            row_count - 1,
        )

    def test_publish_and_restore_clear_deleted_room(self):
        lesson = (
            Lesson.objects.filter(
                study_plan__semester=self.semester, time_slot__isnull=False
            )
            .order_by("id")
            .first()
        )
        room = Room.objects.create(
            title="Тестова аудиторія версій",
            building="1",
            capacity=30,
            room_type=RoomType.objects.order_by("id").first(),
        )
        lesson.room = room
        lesson.save(update_fields=["room"])
        plan_id = lesson.study_plan_id
        slot_id = lesson.time_slot_id

        version = create_version(self.semester, source="manual")
        room_id = room.id
        room.delete()

        result = publish(version)

        self.assertEqual(result["room_cleared"], 1)
        self.assertEqual(
            PublishedLesson.objects.get(
                version=version, study_plan_id=plan_id, time_slot_id=slot_id
            ).room_id,
            None,
        )
        restored = restore(version)

        self.assertGreaterEqual(restored["room_cleared"], 1)
        self.assertTrue(
            Lesson.objects.filter(
                study_plan_id=plan_id, time_slot_id=slot_id, room__isnull=True
            ).exists()
        )
        self.assertFalse(
            Lesson.objects.filter(
                study_plan_id=plan_id, time_slot_id=slot_id, room_id=room_id
            ).exists()
        )

    def test_current_metrics_invalid_constraint_returns_empty(self):
        plans = list(
            StudyPlan.objects.filter(semester=self.semester).order_by("id")[:2]
        )
        leader, follower = plans
        leader_id = leader.id
        leader.delete()

        SemesterConstraint.objects.create(
            semester=self.semester,
            configuration={
                "type": "sequential_lessons",
                "value": {
                    "leader_plan_id": leader_id,
                    "follower_plan_id": follower.id,
                    "time_gap": 0,
                },
            },
        )

        self.assertEqual(current_metrics(self.semester), {})

    def test_restore_while_run_active_raises(self):
        version = create_version(self.semester, source="manual")
        GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now(),
        )

        with self.assertRaises(GenerationRunning):
            restore(version)

    def test_restore_rebuilds_same_lessons(self):
        version = create_version(self.semester, source="manual")
        rows = lambda: Counter(
            Lesson.objects.filter(study_plan__semester=self.semester).values_list(
                "study_plan_id", "time_slot_id", "room_id", "is_locked"
            )
        )
        before = rows()
        Lesson.objects.filter(study_plan__semester=self.semester).delete()

        result = restore(version)

        self.assertEqual(result["restored"], len(version.lessons))
        self.assertEqual(rows(), before)

    def test_compare_moved_and_penalty(self):
        first = create_version(self.semester, source="manual")

        same = compare(first, first)
        self.assertEqual(same["moved"], 0)
        self.assertIn("a", same["penalty"])
        self.assertIn("b", same["penalty"])

        lesson = (
            Lesson.objects.filter(
                study_plan__semester=self.semester, time_slot__isnull=False
            )
            .order_by("id")
            .first()
        )
        occupied = set(
            Lesson.objects.filter(study_plan_id=lesson.study_plan_id).values_list(
                "time_slot_id", flat=True
            )
        )
        free_slot = (
            TimeSlot.objects.filter(semester=self.semester)
            .exclude(id__in=occupied)
            .order_by("id")
            .first()
        )
        self.assertIsNotNone(free_slot)
        lesson.time_slot = free_slot
        lesson.room = None
        lesson.save(update_fields=["time_slot", "room"])

        second = create_version(self.semester, source="manual")
        result = compare(first, second)

        self.assertEqual(result["moved"], 1)
        self.assertIn("a", result["penalty"])
        self.assertIn("b", result["penalty"])
