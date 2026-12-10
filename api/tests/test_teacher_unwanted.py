"""Teacher soft preferences: ``unwanted_time`` feeds the penalty snapshot."""

from datetime import date

from rest_framework import status

from api.models import Lesson
from api.services.generator import ScheduleGenerator
from api.services.scheduling.django_adapter import (
    build_snapshot,
    feasibility_issues,
)
from api.services.scheduling.snapshot import TeacherUnwanted
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    DEFAULT_TIME_SCHEDULE,
    make_constraint,
    make_group,
    make_room,
    make_semester,
    make_study_plan,
    make_teacher,
)

CONSTRAINTS_URL = "/api/semester_constraints/"

MONDAY = date(2026, 9, 7)
FRIDAY = date(2026, 9, 11)


def week_config(periods=3):
    return {
        "time_schedule": [list(pair) for pair in DEFAULT_TIME_SCHEDULE[:periods]],
        "weekends": ["Saturday", "Sunday"],
    }


def week_semester(name="Семестр 1"):
    semester = make_semester(
        name=name, start_date=MONDAY, end_date=FRIDAY, config=week_config()
    )
    semester.synchronize_slots()
    return semester


class UnwantedSnapshotTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = week_semester()
        self.teacher = make_teacher()
        make_study_plan(self.semester, teacher=self.teacher, amount=1)

    def test_entries_are_deduplicated_and_sorted(self):
        make_constraint(
            self.semester,
            {"type": "unwanted_time", "value": {"5": [5, 6], "1": [1]}},
            teacher=self.teacher,
        )
        make_constraint(
            self.semester,
            {"type": "unwanted_time", "value": {"1": [1], "3": [2]}},
            teacher=self.teacher,
        )

        snapshot = build_snapshot(self.semester)

        self.assertEqual(
            snapshot.teacher_unwanted,
            (
                TeacherUnwanted(self.teacher.id, 1, 1),
                TeacherUnwanted(self.teacher.id, 3, 2),
                TeacherUnwanted(self.teacher.id, 5, 5),
                TeacherUnwanted(self.teacher.id, 5, 6),
            ),
        )

    def test_inactive_constraint_is_ignored(self):
        make_constraint(
            self.semester,
            {"type": "unwanted_time", "value": {"1": [1]}},
            teacher=self.teacher,
            is_active=False,
        )

        self.assertEqual(build_snapshot(self.semester).teacher_unwanted, ())


class UnwantedValidationTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = week_semester()
        self.teacher = make_teacher()

    def post(self, configuration, **extra):
        payload = {
            "semester": self.semester.id,
            "teacher": self.teacher.id,
            "configuration": configuration,
        }
        payload.update(extra)
        return self.client.post(CONSTRAINTS_URL, payload, format="json")

    def assert_invalid(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.content
        )
        self.assertEqual(response.data["code"], "invalid_constraint")

    def test_group_scope_is_refused(self):
        group = make_group()
        response = self.client.post(
            CONSTRAINTS_URL,
            {
                "semester": self.semester.id,
                "group": group.id,
                "configuration": {"type": "unwanted_time", "value": {"1": [1]}},
            },
            format="json",
        )
        self.assert_invalid(response)

    def test_weekday_out_of_range_is_refused(self):
        self.assert_invalid(
            self.post({"type": "unwanted_time", "value": {"8": [1]}})
        )

    def test_period_zero_is_refused(self):
        self.assert_invalid(
            self.post({"type": "unwanted_time", "value": {"1": [0]}})
        )


class UnwantedFeasibilityTests(StaffAPITestCase):
    def test_soft_preference_never_blocks(self):
        semester = week_semester()
        teacher = make_teacher()
        make_study_plan(semester, teacher=teacher, amount=4)
        make_room(capacity=30)

        before = feasibility_issues(semester)

        available = {}
        for slot in semester.timeslots.filter(is_available=True):
            available.setdefault(str(slot.date.isoweekday()), []).append(
                slot.period_number
            )
        make_constraint(
            semester,
            {"type": "unwanted_time", "value": available},
            teacher=teacher,
        )

        self.assertEqual(feasibility_issues(semester), before)


class UnwantedPenaltyTests(StaffAPITestCase):
    def test_metrics_count_lessons_in_unwanted_slots(self):
        semester = week_semester()
        group = make_group(amount=20)
        make_room(capacity=30)
        teacher = make_teacher()
        make_study_plan(semester, teacher=teacher, group=group, amount=3)
        make_constraint(
            semester,
            {"type": "unwanted_time", "value": {"1": [1]}},
            teacher=teacher,
        )

        result = ScheduleGenerator(semester.id).generate()

        placed = Lesson.objects.filter(
            study_plan__semester=semester,
            study_plan__teacher=teacher,
            time_slot__isnull=False,
        ).select_related("time_slot")
        expected = sum(
            1
            for lesson in placed
            if lesson.time_slot.date.isoweekday() == 1
            and lesson.time_slot.period_number == 1
        )

        self.assertEqual(result["metrics"]["placed"], 3)
        self.assertEqual(result["metrics"]["unwanted"], expected)
