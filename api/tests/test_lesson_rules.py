"""Checked lesson edits, constraint overrides and slot diagnostics (plan 0003 T6)."""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    make_class_type,
    make_constraint,
    make_group,
    make_lesson,
    make_room,
    make_room_type,
    make_semester,
    make_stream,
    make_study_plan,
    make_subject,
    make_teacher,
)


class LessonRuleTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester()
        self.semester.synchronize_slots()
        self.all_slots = list(
            self.semester.timeslots.order_by('date', 'period_number')
        )
        self.s1, self.s2, self.s3 = self.all_slots[:3]
        self.group = make_group()
        self.teacher = make_teacher()
        self.subject = make_subject()
        self.plan = make_study_plan(
            self.semester,
            subject=self.subject,
            teacher=self.teacher,
            group=self.group,
        )
        self.room = make_room(title='101', capacity=30)
        self.lesson = make_lesson(self.plan, time_slot=self.s1, room=self.room)

    def url(self, lesson=None):
        return f'/api/lessons/{(lesson or self.lesson).id}/'

    def patch(self, data, lesson=None):
        return self.client.patch(self.url(lesson), data, format='json')

    def codes(self, response):
        return [item['code'] for item in response.data['violations']]

    def assert_conflict(self, response, code):
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'lesson_conflict')
        self.assertIn(code, self.codes(response))

    def assert_constraint(self, response, code):
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'constraint_violation')
        self.assertIn(code, self.codes(response))

    def test_01_teacher_busy(self):
        other = make_study_plan(
            self.semester,
            teacher=self.teacher,
            group=make_group(name='Г-2'),
        )
        make_lesson(other, time_slot=self.s2)

        response = self.patch({'time_slot': self.s2.id})

        self.assert_conflict(response, 'teacher_busy')

    def test_02_group_busy(self):
        other = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            group=self.group,
        )
        make_lesson(other, time_slot=self.s2)

        response = self.patch({'time_slot': self.s2.id})

        self.assert_conflict(response, 'group_busy')

    def test_03_stream_busy(self):
        stream = make_stream(name='Потік 1', groups=[self.group])
        other = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            stream=stream,
        )
        make_lesson(other, time_slot=self.s2)

        response = self.patch({'time_slot': self.s2.id})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'lesson_conflict')
        codes = self.codes(response)
        self.assertTrue(
            'group_busy' in codes or 'stream_busy' in codes,
            codes,
        )

    def test_04_slot_other_semester(self):
        other_semester = make_semester(name='Семестр 2')
        other_semester.synchronize_slots()
        other_slot = other_semester.timeslots.order_by(
            'date', 'period_number'
        ).first()

        response = self.patch({'time_slot': other_slot.id})

        self.assert_conflict(response, 'slot_other_semester')

    def test_05_slot_unavailable(self):
        self.s2.is_available = False
        self.s2.save()

        response = self.patch({'time_slot': self.s2.id})

        self.assert_conflict(response, 'slot_unavailable')

    def test_06_room_replaced_when_old_room_busy(self):
        other_room = make_room(title='102', capacity=30)
        other = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            group=make_group(name='Г-2'),
        )
        make_lesson(other, time_slot=self.s2, room=self.room)

        response = self.patch({'time_slot': self.s2.id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['room'], other_room.id)

    def test_07_room_kept_when_old_room_free(self):
        response = self.patch({'time_slot': self.s2.id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['room'], self.room.id)

    def test_08_no_room(self):
        big_group = make_group(name='Велика', amount=100)
        plan = make_study_plan(self.semester, group=big_group)
        lesson = make_lesson(plan, time_slot=self.s1)

        response = self.patch({'time_slot': self.s2.id}, lesson=lesson)

        self.assert_conflict(response, 'no_room')

    def test_09_requested_room_violations(self):
        rt1 = make_room_type(name='Лекційна')
        rt2 = make_room_type(name='Лабораторія')
        self.plan.required_room_type = rt2
        self.plan.save()
        wrong_type = make_room(title='201', capacity=30, room_type=rt1)

        response = self.patch({'room': wrong_type.id})

        self.assert_conflict(response, 'room_type')

        self.plan.required_room_type = None
        self.plan.save()
        small = make_room(title='202', capacity=10)

        response = self.patch({'room': small.id})

        self.assert_conflict(response, 'room_capacity')

        busy = make_room(title='203', capacity=30)
        other = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            group=make_group(name='Г-2'),
        )
        make_lesson(other, time_slot=self.s1, room=busy)

        response = self.patch({'room': busy.id})

        self.assert_conflict(response, 'room_busy')

    def test_10_day_off_and_confirm(self):
        make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [self.s2.date.isoweekday()]},
            teacher=self.teacher,
        )

        response = self.patch({'time_slot': self.s2.id})

        self.assert_constraint(response, 'day_off')

        response = self.patch(
            {'time_slot': self.s2.id, 'confirm_constraints': True}
        )

        self.assertEqual(response.status_code, 200)

    def test_11a_time_block(self):
        make_constraint(
            self.semester,
            {
                'type': 'time_block',
                'value': {str(self.s2.date.isoweekday()): [self.s2.period_number]},
            },
            teacher=self.teacher,
        )

        response = self.patch({'time_slot': self.s2.id})

        self.assert_constraint(response, 'time_block')

    def test_11b_max_daily(self):
        make_constraint(
            self.semester,
            {'type': 'max_daily_lessons', 'value': 1},
            teacher=self.teacher,
        )
        other = make_study_plan(
            self.semester,
            teacher=self.teacher,
            group=make_group(name='Г-2'),
        )
        make_lesson(other, time_slot=self.s3)

        response = self.patch({'time_slot': self.s2.id})

        self.assert_constraint(response, 'max_daily')

    def test_11c_exam_per_day(self):
        exam_type = make_class_type('Екзамен')
        group = make_group(name='Екз-група')
        moved_plan = make_study_plan(
            self.semester, group=group, class_type=exam_type
        )
        moved_lesson = make_lesson(moved_plan, time_slot=self.s3)
        other_plan = make_study_plan(
            self.semester, group=group, class_type=exam_type
        )
        make_lesson(other_plan, time_slot=self.s1)

        response = self.patch(
            {'time_slot': self.s2.id}, lesson=moved_lesson
        )

        self.assert_constraint(response, 'exam_per_day')

    def test_11d_chain_order(self):
        leader_plan = make_study_plan(self.semester)
        follower_plan = make_study_plan(self.semester)
        make_lesson(leader_plan, time_slot=self.s1)
        follower_lesson = make_lesson(follower_plan, time_slot=None)
        make_constraint(
            self.semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader_plan.id,
                    'follower_plan_id': follower_plan.id,
                    'time_gap': 1,
                },
            },
        )

        response = self.patch(
            {'time_slot': self.s3.id}, lesson=follower_lesson
        )

        self.assert_constraint(response, 'chain_order')

    def test_12_locked_lesson(self):
        self.lesson.is_locked = True
        self.lesson.save()

        response = self.patch({'time_slot': self.s2.id})
        self.assert_conflict(response, 'lesson_locked')

        response = self.patch(
            {'time_slot': self.s2.id, 'is_locked': False}
        )
        self.assert_conflict(response, 'lesson_locked')

        response = self.patch({'is_locked': False})
        self.assertEqual(response.status_code, 200)

    def test_13_study_plan_change_rejected(self):
        other_plan = make_study_plan(self.semester)

        response = self.patch({'study_plan': other_plan.id})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data,
            {
                'study_plan': [
                    'Навчальний план заняття змінювати не можна'
                ]
            },
        )

    def test_14_move_to_null(self):
        response = self.patch({'time_slot': None})

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['room'])
        self.lesson.refresh_from_db()
        self.assertIsNone(self.lesson.time_slot)

    def test_15_anonymous_patch_is_401(self):
        self.client.force_authenticate(None)

        response = self.patch({'time_slot': self.s2.id})

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data['code'], 'not_authenticated')

    def test_16_conflict_body_shape(self):
        other = make_study_plan(
            self.semester,
            teacher=self.teacher,
            group=make_group(name='Г-2'),
        )
        make_lesson(other, time_slot=self.s2)

        response = self.patch({'time_slot': self.s2.id})

        self.assertEqual(response.status_code, 409)
        self.assertIsInstance(response.data['detail'], str)
        self.assertTrue(response.data['detail'])
        self.assertEqual(response.data['code'], 'lesson_conflict')
        violations = response.data['violations']
        self.assertIsInstance(violations, list)
        self.assertTrue(violations)
        for violation in violations:
            self.assertEqual(
                set(violation), {'code', 'level', 'detail'}
            )
            self.assertIn(violation['level'], ('conflict', 'constraint'))
            self.assertTrue(violation['detail'])

    def test_17_slot_report(self):
        self.lesson.delete()
        plan = make_study_plan(
            self.semester, teacher=self.teacher, group=self.group
        )
        lesson = make_lesson(plan, time_slot=self.s3, room=self.room)
        other_plan = make_study_plan(
            self.semester,
            teacher=self.teacher,
            group=make_group(name='Г-2'),
        )
        make_lesson(other_plan, time_slot=self.s2)
        make_constraint(
            self.semester,
            {
                'type': 'time_block',
                'value': {
                    str(self.s1.date.isoweekday()): [self.s1.period_number]
                },
            },
            group=self.group,
        )

        response = self.client.get(f'{self.url(lesson)}slots/')

        self.assertEqual(response.status_code, 200)
        report = response.data
        self.assertEqual(report['lesson'], lesson.id)
        self.assertFalse(report['locked'])
        by_slot = {item['slot']: item for item in report['slots']}
        self.assertEqual(by_slot[self.s1.id]['status'], 'constraint')
        self.assertEqual(by_slot[self.s1.id]['codes'], ['time_block'])
        self.assertEqual(by_slot[self.s2.id]['status'], 'conflict')
        self.assertEqual(by_slot[self.s2.id]['codes'], ['teacher_busy'])
        self.assertEqual(by_slot[self.s3.id]['status'], 'ok')
        self.assertEqual(by_slot[self.s3.id]['codes'], [])
        self.assertEqual(by_slot[self.s3.id]['room'], self.room.id)
        expected_blocks = self.semester.timeslots.filter(
            is_available=True,
            day_of_week=self.s1.day_of_week,
            period_number=self.s1.period_number,
        ).count()
        self.assertEqual(
            report['summary'],
            {'time_block': expected_blocks, 'teacher_busy': 1},
        )
        self.assertEqual(
            len(report['slots']),
            self.semester.timeslots.filter(is_available=True).count(),
        )

        self.client.force_authenticate(None)
        response = self.client.get(f'{self.url(lesson)}slots/')
        # Slot diagnostics are staff-only: public readers get published copies,
        # so a live lesson id has no public detail route (plan 0014 Task 5).
        self.assertEqual(response.status_code, 404)

    def test_18_slot_report_query_count_is_constant(self):
        def add_lessons(start, count):
            for index in range(start, start + count):
                plan = make_study_plan(
                    self.semester,
                    group=make_group(name=f'К-{index}'),
                )
                make_lesson(plan, time_slot=self.all_slots[index])

        add_lessons(3, 3)

        with CaptureQueriesContext(connection) as first:
            response = self.client.get(f'{self.url()}slots/')
            self.assertEqual(response.status_code, 200)

        add_lessons(6, 17)

        with CaptureQueriesContext(connection) as second:
            response = self.client.get(f'{self.url()}slots/')
            self.assertEqual(response.status_code, 200)

        self.assertEqual(len(second), len(first))

    def test_19_explicit_room_clear(self):
        response = self.patch({'room': None})

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['room'])
        self.lesson.refresh_from_db()
        self.assertIsNone(self.lesson.room)
        self.assertEqual(self.lesson.time_slot_id, self.s1.id)

    def test_20_create_with_slot_assigns_room(self):
        plan = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            group=make_group(name='Г-2', amount=20),
        )

        response = self.client.post(
            '/api/lessons/',
            {'study_plan': plan.id, 'time_slot': self.s2.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['room'], self.room.id)

    def test_21_create_without_slot_has_no_room(self):
        plan = make_study_plan(
            self.semester,
            teacher=make_teacher(name='Петренко П. П.'),
            group=make_group(name='Г-3', amount=20),
        )

        response = self.client.post(
            '/api/lessons/',
            {'study_plan': plan.id},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.data['room'])
