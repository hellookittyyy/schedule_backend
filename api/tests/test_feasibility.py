"""Tests for the static semester feasibility report (plan 0003 phase 3, T4).

The pure part builds ``Snapshot`` values by hand and checks the ordering and
wording of the issues; the API part covers the endpoint, the generate response
and the query count of the report.
"""

from datetime import date

from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APITestCase

from api.models import StudyPlan
from api.services.scheduling.feasibility import check
from api.services.scheduling.snapshot import (
    DayOff,
    LockedPlacement,
    MaxDaily,
    TimeBlock,
)
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    make_class_type,
    make_group,
    make_room,
    make_room_type,
    make_semester,
    make_study_plan,
    make_subject,
    make_teacher,
)
from api.tests.test_scheduling_core import (
    make_plan,
    make_room as make_room_spec,
    make_snapshot,
    make_slot,
)

MONDAY = date(2026, 9, 7)
TUESDAY = date(2026, 9, 8)

ONE_SLOT_CONFIG = {"time_schedule": [["08:30", "09:50"]], "weekends": []}


def codes(issues):
    return [issue.code for issue in issues]


def issues_of(issues, code):
    return [issue for issue in issues if issue.code == code]


class FeasibilityCheckTests(SimpleTestCase):
    def test_teacher_overload_reports_demand_above_capacity(self):
        slots = [make_slot(index, period=index) for index in range(1, 5)]

        plans = [make_plan(1, teacher_id=1, group_ids=(), remaining=5)]
        issues = check(
            make_snapshot(plans, slots, [make_room_spec(1, capacity=30)])
        )
        self.assertEqual(codes(issues), ["teacher_overload"])
        self.assertEqual(issues[0].numbers, {"demand": 5, "capacity": 4})

        plans = [make_plan(1, teacher_id=1, group_ids=(), remaining=4)]
        self.assertEqual(
            check(make_snapshot(plans, slots, [make_room_spec(1, capacity=30)])),
            [],
        )

    def test_day_off_reduces_that_teachers_capacity_only(self):
        slots = [
            make_slot(1, MONDAY, 1),
            make_slot(2, MONDAY, 2),
            make_slot(3, TUESDAY, 1),
            make_slot(4, TUESDAY, 2),
        ]
        plans = [make_plan(1, teacher_id=7, group_ids=(), remaining=4)]
        rooms = [make_room_spec(1, capacity=30)]

        self.assertEqual(check(make_snapshot(plans, slots, rooms)), [])

        monday_off = DayOff("teacher", 7, (MONDAY.isoweekday(),))
        issues = check(
            make_snapshot(plans, slots, rooms, day_offs=(monday_off,))
        )
        self.assertEqual(codes(issues), ["teacher_overload"])
        self.assertEqual(issues[0].numbers, {"demand": 4, "capacity": 2})

        other_teacher_off = DayOff("teacher", 8, (MONDAY.isoweekday(),))
        self.assertEqual(
            check(
                make_snapshot(
                    plans, slots, rooms, day_offs=(other_teacher_off,)
                )
            ),
            [],
        )

    def test_time_block_removes_matching_weekday_and_period(self):
        slots = [
            make_slot(1, MONDAY, 1),
            make_slot(2, MONDAY, 2),
            make_slot(3, TUESDAY, 1),
            make_slot(4, TUESDAY, 2),
        ]
        plans = [make_plan(1, teacher_id=7, group_ids=(), remaining=3)]
        block = TimeBlock("teacher", 7, ((MONDAY.isoweekday(), (1, 2)),))

        issues = check(
            make_snapshot(
                plans, slots, [make_room_spec(1, capacity=30)], time_blocks=(block,)
            )
        )
        self.assertEqual(codes(issues), ["teacher_overload"])
        self.assertEqual(issues[0].numbers, {"demand": 3, "capacity": 2})

    def test_max_daily_caps_capacity_per_date(self):
        slots = [make_slot(1, MONDAY, 1), make_slot(2, MONDAY, 2)]
        plans = [make_plan(1, teacher_id=7, group_ids=(), remaining=2)]
        limit = MaxDaily("teacher", 7, 1)

        issues = check(
            make_snapshot(
                plans, slots, [make_room_spec(1, capacity=30)], max_daily=(limit,)
            )
        )
        self.assertEqual(codes(issues), ["teacher_overload"])
        self.assertEqual(issues[0].numbers, {"demand": 2, "capacity": 1})

    def test_locked_placements_count_towards_demand(self):
        slots = [make_slot(index, period=index) for index in range(1, 4)]
        plans = [make_plan(1, teacher_id=1, group_ids=(), remaining=2)]
        locked = (
            LockedPlacement(1, 1, None),
            LockedPlacement(1, 2, None),
        )

        issues = check(
            make_snapshot(
                plans,
                slots,
                [make_room_spec(1, capacity=30)],
                locked=locked,
            )
        )
        self.assertEqual(codes(issues), ["teacher_overload"])
        self.assertEqual(issues[0].numbers, {"demand": 4, "capacity": 3})

    def test_stream_plan_counts_for_every_group(self):
        plan = make_plan(
            1,
            teacher_id=1,
            stream_id=10,
            group_ids=(1, 2),
            audience=40,
            remaining=3,
        )
        slots = [make_slot(1, period=1), make_slot(2, period=2)]
        issues = check(
            make_snapshot([plan], slots, [make_room_spec(1, capacity=60)])
        )

        group_issues = issues_of(issues, "group_overload")
        self.assertEqual([issue.entity["id"] for issue in group_issues], [1, 2])
        for issue in group_issues:
            self.assertEqual(issue.entity["type"], "group")
            self.assertEqual(issue.severity, "block")
            self.assertEqual(issue.numbers, {"demand": 3, "capacity": 2})

    def test_no_room_reports_largest_room_of_required_type(self):
        slots = [make_slot(index, period=index) for index in range(1, 4)]
        plan = make_plan(
            1,
            teacher_id=1,
            group_ids=(),
            audience=35,
            room_type_id=2,
            remaining=1,
        )
        rooms = [
            make_room_spec(1, type_id=2, capacity=20),
            make_room_spec(2, type_id=2, capacity=32),
        ]

        issues = check(make_snapshot([plan], slots, rooms))
        self.assertEqual(codes(issues), ["no_room"])
        self.assertEqual(issues[0].numbers, {"audience": 35, "largest": 32})
        self.assertIn("35 місць", issues[0].detail)
        self.assertIn("найбільша — 32", issues[0].detail)

    def test_no_room_without_any_room_of_the_required_type(self):
        plan = make_plan(
            1,
            teacher_id=1,
            group_ids=(),
            audience=35,
            room_type_id=2,
            remaining=1,
        )
        rooms = [make_room_spec(1, type_id=1, capacity=40)]

        issues = check(
            make_snapshot([plan], [make_slot(1)], rooms)
        )
        no_room = issues_of(issues, "no_room")
        self.assertEqual(len(no_room), 1)
        self.assertEqual(no_room[0].numbers, {"audience": 35, "largest": 0})
        self.assertEqual(
            no_room[0].detail,
            f"{plan.label}: немає жодної аудиторії потрібного типу",
        )

    def test_untyped_plan_accepts_any_room_type(self):
        plan = make_plan(
            1,
            teacher_id=1,
            group_ids=(),
            audience=35,
            room_type_id=None,
            remaining=1,
        )
        rooms = [make_room_spec(1, type_id=3, capacity=40)]

        self.assertEqual(
            check(make_snapshot([plan], [make_slot(1)], rooms)), []
        )

    def test_plan_without_remaining_lessons_has_no_room_issue(self):
        plan = make_plan(
            1,
            teacher_id=1,
            group_ids=(),
            audience=35,
            room_type_id=2,
            remaining=0,
        )

        self.assertEqual(
            check(make_snapshot([plan], [make_slot(1)], [])), []
        )

    def test_room_type_overload_is_a_warning(self):
        plans = [
            make_plan(
                index,
                teacher_id=index,
                group_ids=(),
                audience=10,
                room_type_id=2,
                remaining=1,
            )
            for index in range(1, 5)
        ]
        slots = [make_slot(index, period=index) for index in range(1, 4)]
        rooms = [make_room_spec(1, type_id=2, capacity=99)]

        issues = check(make_snapshot(plans, slots, rooms))
        self.assertEqual(codes(issues), ["room_type_overload"])
        self.assertEqual(issues[0].severity, "warn")
        self.assertEqual(issues[0].numbers, {"demand": 4, "capacity": 3})

    def test_issue_order_is_severity_then_code(self):
        plan = make_plan(
            1,
            teacher_id=1,
            group_id=1,
            audience=35,
            room_type_id=2,
            remaining=5,
        )
        slots = [make_slot(index, period=index) for index in range(1, 4)]
        rooms = [make_room_spec(1, type_id=2, capacity=20)]

        issues = check(make_snapshot([plan], slots, rooms))
        self.assertEqual(
            codes(issues),
            [
                "teacher_overload",
                "group_overload",
                "no_room",
                "room_type_overload",
            ],
        )
        self.assertEqual(
            [issue.severity for issue in issues],
            ["block", "block", "block", "warn"],
        )

    def test_issues_of_one_code_are_sorted_by_entity_id(self):
        plans = [
            make_plan(1, teacher_id=2, group_ids=(), remaining=2),
            make_plan(2, teacher_id=1, group_ids=(), remaining=2),
        ]
        issues = check(
            make_snapshot(plans, [make_slot(1)], [make_room_spec(1, capacity=30)])
        )
        teacher_issues = issues_of(issues, "teacher_overload")
        self.assertEqual(
            [issue.entity["id"] for issue in teacher_issues], [1, 2]
        )
        self.assertEqual(codes(issues), ["teacher_overload", "teacher_overload"])

    def test_names_are_used_and_missing_entities_fall_back_to_id(self):
        plan = make_plan(1, teacher_id=1, group_id=5, remaining=2)
        snapshot = make_snapshot(
            [plan], [make_slot(1)], [make_room_spec(1, capacity=30)]
        )

        issues = check(snapshot, {("teacher", 1): "Шевченко І. І."})
        teacher_issue = issues_of(issues, "teacher_overload")[0]
        group_issue = issues_of(issues, "group_overload")[0]
        self.assertEqual(teacher_issue.entity["name"], "Шевченко І. І.")
        self.assertIn("Шевченко І. І.", teacher_issue.detail)
        self.assertEqual(group_issue.entity["name"], "№5")
        self.assertIn("№5", group_issue.detail)

        unnamed = check(snapshot)
        self.assertEqual(unnamed[0].entity["name"], "№1")
        self.assertIn("№1", unnamed[0].detail)
        self.assertEqual(unnamed[1].entity["name"], "№5")


class FeasibilityEndpointTests(APITestCase):
    def setUp(self):
        self.semester = make_semester(
            start_date=MONDAY, end_date=MONDAY, config=ONE_SLOT_CONFIG
        )
        self.semester.synchronize_slots()
        self.teacher = make_teacher("Петренко П. П.")
        self.group = make_group("Г-1", amount=20)
        make_room(capacity=30)
        make_study_plan(
            self.semester,
            teacher=self.teacher,
            group=self.group,
            amount=2,
        )

    def test_anonymous_get_returns_the_report(self):
        response = self.client.get(
            reverse("semester-feasibility", args=[self.semester.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["semester"], self.semester.id)
        self.assertIsInstance(response.data["issues"], list)

        overloads = [
            issue
            for issue in response.data["issues"]
            if issue["code"] == "teacher_overload"
        ]
        self.assertEqual(len(overloads), 1)
        self.assertEqual(overloads[0]["entity"]["name"], self.teacher.name)
        self.assertEqual(
            overloads[0]["numbers"], {"demand": 2, "capacity": 1}
        )

    def test_semester_without_plans_has_no_issues(self):
        semester = make_semester(name="Порожній")

        response = self.client.get(
            reverse("semester-feasibility", args=[semester.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["issues"], [])

    def test_unknown_semester_returns_404(self):
        response = self.client.get(
            reverse("semester-feasibility", args=[999999])
        )

        self.assertEqual(response.status_code, 404)


class FeasibilityGenerateTests(StaffAPITestCase):
    def test_generate_response_carries_issues(self):
        semester = make_semester(
            start_date=MONDAY, end_date=MONDAY, config=ONE_SLOT_CONFIG
        )
        semester.synchronize_slots()
        teacher = make_teacher("Петренко П. П.")
        make_room(capacity=30)
        make_study_plan(
            semester,
            teacher=teacher,
            group=make_group("Г-1", amount=20),
            amount=2,
        )

        response = self.client.post(
            "/api/generate-schedule/",
            {"semester_id": semester.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data["issues"], list)
        self.assertIn(
            "teacher_overload",
            [issue["code"] for issue in response.data["issues"]],
        )


class FeasibilityQueryCountTests(APITestCase):
    def make_semester_with_plans(self, name, count):
        semester = make_semester(
            name=name,
            start_date=MONDAY,
            end_date=TUESDAY,
            config=ONE_SLOT_CONFIG,
        )
        semester.synchronize_slots()
        room_type = make_room_type(f"Тип {name}")
        make_room(title=f"{name}-101", capacity=100, room_type=room_type)
        for index in range(count):
            plan = make_study_plan(
                semester,
                subject=make_subject(f"Предмет {name} {index}"),
                teacher=make_teacher(f"Викладач {name} {index}"),
                class_type=make_class_type(),
                group=make_group(f"{name}-Г-{index}", amount=10),
                amount=1,
            )
            StudyPlan.objects.filter(pk=plan.pk).update(
                required_room_type=room_type
            )
        return semester

    def test_query_count_does_not_grow_with_the_number_of_plans(self):
        small = self.make_semester_with_plans("Малий", 2)
        large = self.make_semester_with_plans("Великий", 6)
        small_url = reverse("semester-feasibility", args=[small.id])
        large_url = reverse("semester-feasibility", args=[large.id])

        self.assertEqual(self.client.get(small_url).status_code, 200)
        self.assertEqual(self.client.get(large_url).status_code, 200)

        with CaptureQueriesContext(connection) as small_queries:
            response = self.client.get(small_url)
        self.assertEqual(response.status_code, 200)

        with CaptureQueriesContext(connection) as large_queries:
            response = self.client.get(large_url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(small_queries), len(large_queries))
