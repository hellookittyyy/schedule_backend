from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from api.models import (
    ClassType,
    Group,
    Lesson,
    Room,
    RoomType,
    Semester,
    Stream,
    StudyPlan,
    Subject,
    Teacher,
)
from api.services.scheduling.django_adapter import feasibility_issues

DEMO = "Демо"


def run_seed(*args):
    out = StringIO()
    call_command("seed_demo", *args, stdout=out)
    return out.getvalue()


def demo_snapshot():
    return {
        "semesters": Semester.objects.filter(name__startswith=DEMO).count(),
        "groups": list(
            Group.objects.filter(name__startswith=DEMO)
            .order_by("name")
            .values_list("name", "amount")
        ),
        "streams": Stream.objects.filter(name__startswith=DEMO).count(),
        "teachers": Teacher.objects.filter(name__startswith=DEMO).count(),
        "subjects": Subject.objects.filter(name__startswith=DEMO).count(),
        "rooms": Room.objects.filter(title__startswith=DEMO).count(),
        "room_types": RoomType.objects.filter(name__startswith=DEMO).count(),
        "class_types": ClassType.objects.filter(name__startswith=DEMO).count(),
        "plans": StudyPlan.objects.filter(
            semester__name__startswith=DEMO
        ).count(),
        "lessons": sum(
            StudyPlan.objects.filter(semester__name__startswith=DEMO).values_list(
                "amount", flat=True
            )
        ),
    }


class SeedDemoTests(TestCase):
    def test_small_seed_creates_expected_data_and_no_blockers(self):
        run_seed("--size", "small")

        semester = Semester.objects.get(name__startswith=DEMO)
        plans = StudyPlan.objects.filter(semester=semester)

        self.assertEqual(Group.objects.filter(name__startswith=DEMO).count(), 6)
        self.assertEqual(Stream.objects.filter(name__startswith=DEMO).count(), 2)
        self.assertEqual(Subject.objects.filter(name__startswith=DEMO).count(), 8)
        self.assertEqual(Room.objects.filter(title__startswith=DEMO).count(), 3)
        self.assertEqual(plans.count(), 56)
        self.assertEqual(sum(plans.values_list("amount", flat=True)), 704)
        self.assertEqual(
            Lesson.objects.filter(study_plan__semester=semester).count(), 0
        )

        blocks = [
            issue
            for issue in feasibility_issues(semester)
            if issue["severity"] == "block"
        ]
        self.assertEqual(blocks, [])

    def test_reset_with_same_seed_is_deterministic(self):
        run_seed("--size", "small", "--seed", "1")
        first = demo_snapshot()

        run_seed("--size", "small", "--seed", "1", "--reset")
        second = demo_snapshot()

        self.assertEqual(first, second)

    def test_reset_keeps_non_demo_data(self):
        room_type = RoomType.objects.create(name="Звичайна аудиторія")
        room = Room.objects.create(
            title="Ауд. 101", building="Корпус 1", capacity=30, room_type=room_type
        )
        group = Group.objects.create(name="Група А", amount=20, start_year=2026)
        semester = Semester.objects.create(
            name="Звичайний семестр",
            start_date="2026-09-01",
            end_date="2026-12-20",
            configuration={},
        )

        run_seed("--size", "small", "--reset")

        self.assertTrue(RoomType.objects.filter(pk=room_type.pk).exists())
        self.assertTrue(Room.objects.filter(pk=room.pk).exists())
        self.assertTrue(Group.objects.filter(pk=group.pk).exists())
        self.assertTrue(Semester.objects.filter(pk=semester.pk).exists())

    def test_second_run_without_reset_is_refused(self):
        run_seed("--size", "small")

        with self.assertRaises(CommandError):
            run_seed("--size", "small")

    def test_generation_places_at_least_95_percent(self):
        run_seed("--size", "small", "--seed", "1", "--generate")

        semester = Semester.objects.get(name__startswith=DEMO)
        lessons = Lesson.objects.filter(study_plan__semester=semester)
        total = lessons.count()
        placed = lessons.filter(time_slot__isnull=False).count()

        self.assertEqual(total, 704)
        self.assertGreaterEqual(placed / total, 0.95)
