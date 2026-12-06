"""Error, rollback and query-count tests for schedule generation."""

from datetime import date
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from api.models import Lesson, TimeSlot
from api.services.generator import ScheduleGenerator
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    DEFAULT_TIME_SCHEDULE,
    make_class_type,
    make_constraint,
    make_group,
    make_lesson,
    make_room,
    make_room_type,
    make_semester,
    make_study_plan,
    make_subject,
    make_teacher,
)

GENERATE_URL = '/api/generate-schedule/'
WEEK_START = date(2026, 9, 7)
WEEK_END = date(2026, 9, 11)


def semester_config(periods=3, weekends=('Saturday', 'Sunday')):
    return {
        'time_schedule': [list(pair) for pair in DEFAULT_TIME_SCHEDULE[:periods]],
        'weekends': list(weekends),
    }


def semester_with_slots(
    name='Семестр 1', start=WEEK_START, end=WEEK_END, periods=3, weekends=('Saturday', 'Sunday')
):
    semester = make_semester(
        name=name,
        start_date=start,
        end_date=end,
        config=semester_config(periods, weekends),
    )
    semester.synchronize_slots()
    return semester


def make_fixture(name='Семестр 1', amount=1, **semester_kwargs):
    semester = semester_with_slots(name=name, **semester_kwargs)
    room_type = make_room_type(f'Тип {name}')
    room = make_room(title=f'{name}-101', capacity=30, room_type=room_type)
    group = make_group(name=f'{name}-Г-1')
    plan = make_study_plan(
        semester,
        subject=make_subject(f'Предмет {name}'),
        teacher=make_teacher(f'Викладач {name}'),
        class_type=make_class_type(),
        group=group,
        amount=amount,
    )
    return semester, room, group, plan


class GeneratorErrorTests(StaffAPITestCase):
    def generate(self, payload):
        return self.client.post(GENERATE_URL, payload, format='json')

    def test_chain_naming_other_semester_plan_is_invalid(self):
        semester, room, group, plan = make_fixture('Семестр 1')
        other_semester = semester_with_slots(name='Семестр 2')
        foreign_plan = make_study_plan(
            other_semester,
            subject=make_subject('Чужий предмет'),
            teacher=make_teacher('Чужий викладач'),
            class_type=make_class_type(),
            group=make_group(name='Чужа група'),
            amount=1,
        )
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': foreign_plan.pk,
                    'follower_plan_id': plan.pk,
                    'time_gap': 1,
                },
            },
        )
        slot = TimeSlot.objects.filter(semester=semester).order_by(
            'date', 'period_number'
        ).first()
        unlocked = make_lesson(plan, time_slot=slot, room=room)

        response = self.generate({'semester_id': semester.pk})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['code'], 'invalid_constraint')
        self.assertTrue(Lesson.objects.filter(pk=unlocked.pk).exists())

    def test_inactive_invalid_constraint_is_ignored(self):
        semester, room, group, plan = make_fixture()
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': 999_999,
                    'follower_plan_id': plan.pk,
                    'time_gap': 1,
                },
            },
            is_active=False,
        )

        response = self.generate({'semester_id': semester.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['success'], True)
        self.assertEqual(response.data['created'], 1)

    def test_unfinished_chain_warns_and_is_skipped(self):
        semester, room, group, leader = make_fixture()
        make_study_plan(
            semester,
            subject=make_subject('Послідовник'),
            teacher=make_teacher('Викладач послідовника'),
            class_type=make_class_type(),
            group=group,
            amount=1,
        )
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {'leader_plan_id': leader.pk, 'time_gap': 1},
            },
        )

        response = self.generate({'semester_id': semester.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['success'], True)
        self.assertTrue(
            any('не обрано' in line for line in response.data['logs']),
            response.data['logs'],
        )

    def test_fully_locked_semester_deletes_leftover(self):
        semester, room, group, plan = make_fixture(
            start=WEEK_START, end=WEEK_START
        )
        slots = list(
            TimeSlot.objects.filter(semester=semester).order_by('period_number')
        )
        locked = make_lesson(plan, time_slot=slots[0], room=room, is_locked=True)
        leftover = make_lesson(plan, time_slot=slots[1])

        response = self.generate({'semester_id': semester.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['success'], True)
        self.assertEqual(response.data['created'], 0)
        self.assertFalse(Lesson.objects.filter(pk=leftover.pk).exists())
        locked.refresh_from_db()
        self.assertEqual(locked.time_slot_id, slots[0].pk)
        self.assertEqual(locked.room_id, room.pk)
        self.assertTrue(locked.is_locked)

    def test_missing_or_non_integer_semester_id(self):
        for payload in ({}, {'semester_id': 'abc'}, {'semester_id': ''}):
            with self.subTest(payload=payload):
                response = self.generate(payload)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.data['code'], 'semester_required')

    def test_unknown_semester_returns_not_found(self):
        response = self.generate({'semester_id': 999_999})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['code'], 'not_found')
        self.assertEqual(response.data['detail'], 'Семестр не знайдено')

    def test_unexpected_exception_rolls_back_and_returns_500(self):
        semester, room, group, plan = make_fixture()
        slot = TimeSlot.objects.filter(semester=semester).order_by(
            'date', 'period_number'
        ).first()
        unlocked = make_lesson(plan, time_slot=slot, room=room)

        def explode(semester_arg, result):
            Lesson.objects.filter(
                study_plan__semester=semester_arg, is_locked=False
            ).delete()
            raise RuntimeError('boom')

        with patch('api.services.generator.write_result', side_effect=explode):
            response = self.generate({'semester_id': semester.pk})

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(response.data['code'], 'generation_failed')
        self.assertEqual(response.data['detail'], 'Не вдалося згенерувати розклад')
        self.assertTrue(Lesson.objects.filter(pk=unlocked.pk).exists())

    def test_query_count_independent_of_slot_count(self):
        two_days, _, _, _ = make_fixture(
            name='Семестр 2 дні',
            amount=2,
            start=date(2026, 9, 7),
            end=date(2026, 9, 8),
            weekends=('Sunday',),
        )
        six_days, _, _, _ = make_fixture(
            name='Семестр 6 днів',
            amount=2,
            start=date(2026, 9, 7),
            end=date(2026, 9, 12),
            weekends=('Sunday',),
        )
        self.assertEqual(TimeSlot.objects.filter(semester=two_days).count(), 6)
        self.assertEqual(TimeSlot.objects.filter(semester=six_days).count(), 18)

        with CaptureQueriesContext(connection) as two_queries:
            ScheduleGenerator(two_days.pk).generate()
        with CaptureQueriesContext(connection) as six_queries:
            ScheduleGenerator(six_days.pk).generate()

        self.assertEqual(len(two_queries), len(six_queries))
        self.assertLessEqual(len(two_queries), 15)
