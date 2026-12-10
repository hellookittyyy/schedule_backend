"""Generation modes: option parsing, optimise mode and penalty metrics."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from api.models import Lesson, Semester
from api.services.generator import ScheduleGenerator, parse_options
from api.services.scheduling.errors import InvalidGenerationOptions
from api.tests.base import StaffAPITestCase

GENERATE_URL = "/api/generate-schedule/"
METRIC_KEYS = {
    "group_gaps",
    "teacher_gaps",
    "day_load",
    "late",
    "unwanted",
    "total",
    "placed",
    "unassigned",
}


def seed_semester():
    call_command("seed_demo", "--size", "small", stdout=StringIO())
    return (
        Semester.objects.filter(name__startswith="Демо").order_by("id").first()
    )


def assert_no_resource_clashes(test, semester_id):
    lessons = (
        Lesson.objects.filter(
            study_plan__semester_id=semester_id, time_slot__isnull=False
        )
        .select_related("study_plan__group", "study_plan__stream", "time_slot")
        .prefetch_related("study_plan__stream__groups")
    )
    rooms = set()
    teachers = set()
    groups = set()
    for lesson in lessons:
        slot_id = lesson.time_slot_id
        room_key = (slot_id, lesson.room_id)
        test.assertNotIn(room_key, rooms, f"room clash at slot {slot_id}")
        rooms.add(room_key)

        plan = lesson.study_plan
        teacher_key = (slot_id, plan.teacher_id)
        test.assertNotIn(
            teacher_key, teachers, f"teacher clash at slot {slot_id}"
        )
        teachers.add(teacher_key)

        if plan.group_id is not None:
            group_ids = [plan.group_id]
        else:
            group_ids = [group.id for group in plan.stream.groups.all()]
        for group_id in group_ids:
            group_key = (slot_id, group_id)
            test.assertNotIn(
                group_key, groups, f"group clash at slot {slot_id}"
            )
            groups.add(group_key)


class GenerateEndpointTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = seed_semester()

    def test_endpoint_stays_greedy_and_adds_metrics(self):
        response = self.client.post(
            GENERATE_URL,
            {"semester_id": self.semester.id, "mode": "optimise"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["mode"], "greedy")
        self.assertNotIn("optimisation", body)
        self.assertEqual(set(body["metrics"]), METRIC_KEYS)
        self.assertEqual(body["created"], body["metrics"]["placed"])
        self.assertEqual(body["unassigned"], body["metrics"]["unassigned"])
        for key in ("success", "created", "unassigned", "logs", "message", "issues"):
            self.assertIn(key, body)


class GeneratorModeTests(TestCase):
    def setUp(self):
        self.semester = seed_semester()
        self.semester_id = self.semester.id

    def test_optimise_is_never_worse_and_keeps_schedule_valid(self):
        greedy = ScheduleGenerator(self.semester_id).generate()
        optimised = ScheduleGenerator(self.semester_id).generate(
            mode="optimise", seed=3, time_budget=2
        )

        start_total = optimised["optimisation"]["start"]["total"]
        self.assertLessEqual(
            (optimised["unassigned"], optimised["metrics"]["total"]),
            (greedy["unassigned"], start_total),
        )
        self.assertEqual(
            optimised["created"] + optimised["unassigned"],
            greedy["created"] + greedy["unassigned"],
        )
        self.assertEqual(optimised["mode"], "optimise")
        assert_no_resource_clashes(self, self.semester_id)

    def test_penalty_weights_come_from_configuration(self):
        configuration = dict(self.semester.configuration or {})
        configuration["penalty_weights"] = {
            "late": 0,
            "day_load": 0,
            "group_gaps": 0,
            "teacher_gaps": 0,
            "unwanted": 0,
        }
        Semester.objects.filter(pk=self.semester.pk).update(
            configuration=configuration
        )

        result = ScheduleGenerator(self.semester_id).generate()
        self.assertEqual(result["metrics"]["total"], 0)

    def test_invalid_options_raise_before_any_write(self):
        cases = (
            {"mode": "fast"},
            {"seed": "x"},
            {"seed": -1},
            {"seed": True},
            {"time_budget": 0},
            {"time_budget": 61},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                before = Lesson.objects.filter(
                    study_plan__semester_id=self.semester_id
                ).count()
                with self.assertRaises(InvalidGenerationOptions) as ctx:
                    ScheduleGenerator(self.semester_id).generate(**kwargs)
                self.assertEqual(ctx.exception.get_codes(), "invalid_options")
                after = Lesson.objects.filter(
                    study_plan__semester_id=self.semester_id
                ).count()
                self.assertEqual(after, before)

    def test_parse_options_defaults_and_boundaries(self):
        self.assertEqual(
            parse_options({}),
            {"mode": "greedy", "seed": 1, "time_budget": 10.0},
        )
        options = parse_options(
            {"mode": "optimise", "seed": 0, "time_budget": 60}
        )
        self.assertEqual(options["mode"], "optimise")
        self.assertEqual(options["seed"], 0)
        self.assertEqual(options["time_budget"], 60.0)
        self.assertIsInstance(options["time_budget"], float)


class GeneratorProgressTests(TestCase):
    def setUp(self):
        self.semester = seed_semester()

    def record(self, **options):
        events = []
        generator = ScheduleGenerator(self.semester.id)
        generator.run(
            report=lambda stage, percent: events.append((stage, percent)),
            **options,
        )
        return events

    def assert_monotonic(self, events):
        percents = [percent for _, percent in events]
        self.assertEqual(percents, sorted(percents))
        self.assertEqual(percents[-1], 100)

    def collapse(self, events):
        stages = []
        for stage, _ in events:
            if not stages or stages[-1] != stage:
                stages.append(stage)
        return stages

    def test_generate_and_run_give_equal_results(self):
        generator = ScheduleGenerator(self.semester.id)
        first = generator.generate(seed=3)
        second = generator.run(seed=3)
        self.assertEqual(first, second)

    def test_greedy_reports_stages_in_order(self):
        events = self.record(seed=3)
        self.assertEqual(
            self.collapse(events), ["snapshot", "placement", "saving"]
        )
        self.assert_monotonic(events)

    def test_optimise_reports_stages_in_order(self):
        events = self.record(mode="optimise", seed=3, time_budget=1)
        self.assertEqual(
            self.collapse(events),
            ["snapshot", "placement", "optimisation", "saving"],
        )
        self.assert_monotonic(events)
