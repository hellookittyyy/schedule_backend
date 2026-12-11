"""Semester iCalendar feed for a group or a teacher (plan 0015)."""

from datetime import date, datetime, timezone as dt_timezone

from django.test import Client, TestCase

from api.services.ical import (
    build_calendar,
    current_semester,
    fold,
    lessons_for,
)
from api.services.versions import create_version, publish
from api.tests.factories import (
    make_class_type,
    make_group,
    make_lesson,
    make_room,
    make_semester,
    make_stream,
    make_study_plan,
    make_subject,
    make_teacher,
)

STAMP = datetime(2026, 12, 1, 10, 0, tzinfo=dt_timezone.utc)


def unfold(text):
    return text.replace("\r\n ", "")


class IcalDataMixin:
    @classmethod
    def setUpTestData(cls):
        cls.semester = make_semester(is_current=True)
        cls.semester.synchronize_slots()
        cls.slots = list(cls.semester.timeslots.order_by("date", "period_number"))

        cls.group = make_group(name="КН-1")
        cls.other_group = make_group(name="КН-9")
        cls.stream = make_stream(name="Потік А", groups=[cls.group])
        cls.teacher = make_teacher(name="Іваненко І. І.")
        cls.teacher2 = make_teacher(name="Петренко П. П.")
        cls.lecture = make_class_type(name="Лекція")
        cls.subject = make_subject(name="Фізика; механіка, ч.1")
        cls.long_subject = make_subject(
            name="Теоретичні основи проєктування розподілених інформаційних систем"
        )
        cls.room = make_room(title="301", building="2")

        cls.own_plan = make_study_plan(
            cls.semester, subject=cls.subject, teacher=cls.teacher,
            class_type=cls.lecture, group=cls.group,
        )
        cls.stream_plan = make_study_plan(
            cls.semester, subject=cls.long_subject, teacher=cls.teacher2,
            class_type=cls.lecture, stream=cls.stream,
        )
        cls.other_plan = make_study_plan(
            cls.semester, subject=cls.subject, teacher=cls.teacher2,
            class_type=cls.lecture, group=cls.other_group,
        )
        cls.own = make_lesson(cls.own_plan, time_slot=cls.slots[0], room=cls.room)
        cls.streamed = make_lesson(cls.stream_plan, time_slot=cls.slots[1])
        cls.other = make_lesson(cls.other_plan, time_slot=cls.slots[2])
        cls.unplaced = make_lesson(cls.own_plan)

        cls.old_semester = make_semester(
            name="Старий", start_date=date(2025, 9, 1), end_date=date(2025, 12, 20)
        )
        cls.old_semester.synchronize_slots()
        old_plan = make_study_plan(
            cls.old_semester, subject=cls.subject, teacher=cls.teacher,
            class_type=cls.lecture, group=cls.group,
        )
        make_lesson(old_plan, time_slot=cls.old_semester.timeslots.first())
        publish(create_version(cls.old_semester, source="manual"))

        cls.version = create_version(cls.semester, source="manual")
        publish(cls.version)


class IcalBuilderTests(IcalDataMixin, TestCase):
    def plan_ids(self, kind, obj_id):
        return [l.study_plan_id for l in lessons_for(kind, obj_id, current_semester())]

    def test_current_semester_prefers_the_flag(self):
        self.assertEqual(current_semester(), self.semester)

    def test_group_gets_own_and_stream_lessons_only(self):
        self.assertEqual(
            self.plan_ids("group", self.group.id),
            [self.own_plan.id, self.stream_plan.id],
        )

    def test_teacher_gets_only_their_lessons(self):
        self.assertEqual(self.plan_ids("teacher", self.teacher.id), [self.own_plan.id])
        self.assertEqual(
            self.plan_ids("teacher", self.teacher2.id),
            [self.stream_plan.id, self.other_plan.id],
        )

    def test_unplaced_and_other_semester_lessons_are_absent(self):
        lessons = list(lessons_for("group", self.group.id, self.semester))
        self.assertEqual(len(lessons), 2)
        self.assertTrue(all(l.time_slot_id for l in lessons))
        self.assertTrue(all(l.semester_id == self.semester.id for l in lessons))

    def calendar(self):
        lessons = lessons_for("group", self.group.id, self.semester)
        return build_calendar(self.group.name, lessons, STAMP)

    def test_lines_fit_in_75_octets_and_unfold_back(self):
        body = self.calendar()
        self.assertTrue(body.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(body.endswith("END:VCALENDAR\r\n"))
        for line in body.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75, line)
        self.assertIn(
            f"SUMMARY:{self.long_subject.name} (Лекція)", unfold(body).split("\r\n")
        )
        self.assertEqual(unfold(body).count("BEGIN:VEVENT"), 2)

    def test_fold_never_splits_a_character(self):
        line = "SUMMARY:" + "ї" * 100
        for part in fold(line).split("\r\n"):
            part.encode("utf-8").decode("utf-8")
            self.assertLessEqual(len(part.encode("utf-8")), 75)
        self.assertEqual(unfold(fold(line)), line)

    def test_dtstart_uses_slot_date_and_start_time(self):
        slot = self.slots[0]
        expected = (
            f"DTSTART;TZID=Europe/Kyiv:{slot.date:%Y%m%d}T{slot.start_time:%H%M%S}"
        )
        lines = unfold(self.calendar()).split("\r\n")
        self.assertIn(expected, lines)
        self.assertIn(
            f"UID:{self.semester.id}-{self.own_plan.id}-{slot.id}@rozklad", lines
        )
        self.assertIn("DTSTAMP:20261201T100000Z", lines)
        self.assertIn("BEGIN:VTIMEZONE", lines)

    def test_text_values_are_escaped(self):
        lines = unfold(self.calendar()).split("\r\n")
        self.assertIn("SUMMARY:Фізика\\; механіка\\, ч.1 (Лекція)", lines)
        self.assertIn("LOCATION:ауд. 301\\, 2", lines)
        self.assertIn("DESCRIPTION:Іваненко І. І. · КН-1", lines)


class IcalViewTests(IcalDataMixin, TestCase):
    def test_group_feed_is_public_calendar(self):
        response = self.client.get(f"/api/ical/group/{self.group.id}.ics")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
        self.assertEqual(response["Cache-Control"], "public, max-age=900")
        self.assertEqual(
            response["Content-Disposition"],
            f'inline; filename="rozklad-group-{self.group.id}.ics"',
        )
        body = unfold(response.content.decode("utf-8"))
        self.assertTrue(body.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertEqual(body.count("BEGIN:VEVENT"), 2)
        self.assertIn("X-WR-CALNAME:Розклад КН-1", body)
        self.version.refresh_from_db()
        stamp = self.version.published_at.astimezone(dt_timezone.utc)
        self.assertIn(f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}", body)

    def test_teacher_feed(self):
        response = self.client.get(f"/api/ical/teacher/{self.teacher.id}.ics")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Disposition"],
            f'inline; filename="rozklad-teacher-{self.teacher.id}.ics"',
        )
        self.assertEqual(response.content.decode("utf-8").count("BEGIN:VEVENT"), 1)

    def test_unknown_id_is_404(self):
        self.assertEqual(self.client.get("/api/ical/group/99999.ics").status_code, 404)
        self.assertEqual(self.client.get("/api/ical/teacher/99999.ics").status_code, 404)

    def test_post_is_not_allowed(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(f"/api/ical/group/{self.group.id}.ics")
        self.assertEqual(response.status_code, 405)


class IcalNoSemesterTests(TestCase):
    def test_empty_but_valid_calendar_without_semesters(self):
        group = make_group(name="КН-0")

        response = self.client.get(f"/api/ical/group/{group.id}.ics")

        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertTrue(body.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(body.endswith("END:VCALENDAR\r\n"))
        self.assertNotIn("BEGIN:VEVENT", body)
