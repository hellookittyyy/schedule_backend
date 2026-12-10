from collections import Counter
from datetime import date, time

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


MIGRATE_FROM = [("api", "0024_generationrun")]
MIGRATE_TO = [("api", "0026_initial_versions")]


class MigrationInitialVersionsTests(TransactionTestCase):
    """Перевіряє RunPython-крок міграції 0026 на стані 0024."""

    migrate_from = MIGRATE_FROM
    migrate_to = MIGRATE_TO

    def setUp(self):
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_from)
        self.old_apps = self.executor.loader.project_state(self.migrate_from).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def _migrate_forward(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.migrate_to)

    def test_publishes_one_initial_version_per_semester_with_lessons(self):
        Semester = self.old_apps.get_model("api", "Semester")
        TimeSlot = self.old_apps.get_model("api", "TimeSlot")
        RoomType = self.old_apps.get_model("api", "RoomType")
        Room = self.old_apps.get_model("api", "Room")
        Group = self.old_apps.get_model("api", "Group")
        Subject = self.old_apps.get_model("api", "Subject")
        Teacher = self.old_apps.get_model("api", "Teacher")
        ClassType = self.old_apps.get_model("api", "ClassType")
        StudyPlan = self.old_apps.get_model("api", "StudyPlan")
        Lesson = self.old_apps.get_model("api", "Lesson")

        configuration = {
            "time_schedule": [["08:30", "09:50"], ["10:00", "11:20"]],
            "weekends": [],
        }
        semester = Semester.objects.create(
            name="Семестр-Версії",
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 20),
            configuration=configuration,
        )
        empty_semester = Semester.objects.create(
            name="Порожній-Версії",
            start_date=date(2027, 2, 1),
            end_date=date(2027, 5, 30),
            configuration=configuration,
        )

        first_slot = TimeSlot.objects.create(
            semester=semester,
            date=date(2026, 9, 1),
            period_number=1,
            start_time=time(8, 30),
            end_time=time(9, 50),
            is_available=True,
        )
        second_slot = TimeSlot.objects.create(
            semester=semester,
            date=date(2026, 9, 1),
            period_number=2,
            start_time=time(10, 0),
            end_time=time(11, 20),
            is_available=True,
        )
        room_type = RoomType.objects.create(name="Лекційна-Версії")
        room = Room.objects.create(
            title="101-Версії", building="1", capacity=30, room_type=room_type
        )
        group = Group.objects.create(name="Г-Версії", amount=20, start_year=2024)
        subject = Subject.objects.create(name="Математика-Версії")
        teacher = Teacher.objects.create(name="Іваненко І. І.")
        class_type = ClassType.objects.create(name="Лекція-Версії")
        plan = StudyPlan.objects.create(
            semester=semester,
            group=group,
            subject=subject,
            teacher=teacher,
            class_type=class_type,
            amount=3,
            duration=1,
        )
        Lesson.objects.create(study_plan=plan, time_slot=first_slot, room=room)
        Lesson.objects.create(study_plan=plan, time_slot=second_slot)
        Lesson.objects.create(study_plan=plan, time_slot=None)

        self._migrate_forward()

        new_apps = (
            MigrationExecutor(connection).loader.project_state(self.migrate_to).apps
        )
        ScheduleVersion = new_apps.get_model("api", "ScheduleVersion")
        PublishedLesson = new_apps.get_model("api", "PublishedLesson")

        versions = ScheduleVersion.objects.filter(semester_id=semester.pk)
        self.assertEqual(versions.count(), 1)
        version = versions.get()
        self.assertEqual(version.number, 1)
        self.assertEqual(version.source, "initial")
        self.assertTrue(version.is_published)
        self.assertIsNotNone(version.published_at)
        self.assertEqual(len(version.lessons), 3)

        expected_rows = [
            [plan.pk, first_slot.pk, room.pk, False],
            [plan.pk, second_slot.pk, None, False],
            [plan.pk, None, None, False],
        ]
        self.assertEqual(version.lessons, expected_rows)

        published = PublishedLesson.objects.filter(version=version)
        self.assertEqual(published.count(), 3)
        self.assertEqual(
            Counter(
                (row.study_plan_id, row.time_slot_id, row.room_id, row.is_locked)
                for row in published
            ),
            Counter((row[0], row[1], row[2], row[3]) for row in expected_rows),
        )

        self.assertEqual(
            ScheduleVersion.objects.filter(semester_id=empty_semester.pk).count(), 0
        )
        self.assertEqual(
            PublishedLesson.objects.filter(semester_id=empty_semester.pk).count(), 0
        )
