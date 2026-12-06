"""Validation of semester constraints at save time (plan 0004 T5)."""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework import status

from api.models import SemesterConstraint
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    make_constraint,
    make_room,
    make_semester,
    make_study_plan,
    make_teacher,
)

URL = '/api/semester_constraints/'


class ConstraintValidationTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester(name='Семестр A')
        self.teacher = make_teacher()

    def post(self, payload):
        return self.client.post(URL, payload, format='json')

    def patch(self, constraint, payload):
        return self.client.patch(
            f'{URL}{constraint.id}/', payload, format='json'
        )

    def assert_invalid(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.content
        )
        self.assertEqual(response.data['code'], 'invalid_constraint')

    def payload(self, configuration, **extra):
        data = {
            'semester': self.semester.id,
            'teacher': self.teacher.id,
            'configuration': configuration,
        }
        data.update(extra)
        return data

    def test_invalid_configurations_are_refused(self):
        cases = [
            ('unknown type', {'type': 'nonsense'}),
            ('day off day 8', {'type': 'day_off', 'days': [8]}),
            ('time block value not dict', {'type': 'time_block', 'value': [1]}),
            ('time block weekday 9', {'type': 'time_block', 'value': {'9': [1]}}),
            ('time block period 0', {'type': 'time_block', 'value': {'1': [0]}}),
            ('max daily zero', {'type': 'max_daily_lessons', 'value': 0}),
        ]
        for name, configuration in cases:
            with self.subTest(name):
                self.assert_invalid(self.post(self.payload(configuration)))

    def test_inactive_invalid_configuration_is_refused(self):
        response = self.post(
            self.payload({'type': 'day_off', 'days': [8]}, is_active=False)
        )
        self.assert_invalid(response)

    def test_valid_configurations_are_accepted(self):
        cases = [
            ('day off', {'type': 'day_off', 'days': [1, 5]}),
            ('time block', {'type': 'time_block', 'value': {'1': [2]}}),
            ('max daily', {'type': 'max_daily_lessons', 'value': 3}),
        ]
        for name, configuration in cases:
            with self.subTest(name):
                response = self.post(self.payload(configuration))
                self.assertEqual(
                    response.status_code, status.HTTP_201_CREATED, response.content
                )

    def test_room_scoped_day_off_is_accepted(self):
        room = make_room()
        response = self.post(
            {
                'semester': self.semester.id,
                'room': room.id,
                'configuration': {'type': 'day_off', 'days': [6]},
            }
        )
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.content
        )

    def test_unfinished_chain_is_accepted(self):
        response = self.post(
            {
                'semester': self.semester.id,
                'configuration': {
                    'type': 'sequential_lessons',
                    'value': {'leader_plan_id': None},
                },
            }
        )
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.content
        )

    def test_valid_chain_is_accepted(self):
        leader = make_study_plan(self.semester)
        follower = make_study_plan(self.semester)
        response = self.post(
            {
                'semester': self.semester.id,
                'configuration': {
                    'type': 'sequential_lessons',
                    'value': {
                        'leader_plan_id': leader.id,
                        'follower_plan_id': follower.id,
                        'time_gap': 0,
                    },
                },
            }
        )
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.content
        )

    def test_chain_without_gap_is_refused(self):
        leader = make_study_plan(self.semester)
        follower = make_study_plan(self.semester)
        response = self.post(
            {
                'semester': self.semester.id,
                'configuration': {
                    'type': 'sequential_lessons',
                    'value': {
                        'leader_plan_id': leader.id,
                        'follower_plan_id': follower.id,
                    },
                },
            }
        )
        self.assert_invalid(response)

    def test_chain_with_plans_of_another_semester_is_refused(self):
        other = make_semester(name='Семестр B')
        leader = make_study_plan(other)
        follower = make_study_plan(other)
        response = self.post(
            {
                'semester': self.semester.id,
                'configuration': {
                    'type': 'sequential_lessons',
                    'value': {
                        'leader_plan_id': leader.id,
                        'follower_plan_id': follower.id,
                        'time_gap': 0,
                    },
                },
            }
        )
        self.assert_invalid(response)

    def test_patch_semester_of_chain_keeps_plans_behind(self):
        other = make_semester(name='Семестр B')
        leader = make_study_plan(self.semester)
        follower = make_study_plan(self.semester)
        constraint = make_constraint(
            self.semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader.id,
                    'follower_plan_id': follower.id,
                    'time_gap': 0,
                },
            },
        )
        self.assert_invalid(self.patch(constraint, {'semester': other.id}))

    def test_patch_is_active_on_teacher_day_off(self):
        constraint = make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [1]},
            teacher=self.teacher,
        )
        response = self.patch(constraint, {'is_active': False})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertFalse(
            SemesterConstraint.objects.get(pk=constraint.pk).is_active
        )

    def test_patch_configuration_without_repeating_teacher(self):
        constraint = make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [2]},
            teacher=self.teacher,
        )
        response = self.patch(
            constraint,
            {'configuration': {'type': 'day_off', 'days': [3]}},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)


class CheckConstraintsCommandTests(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester(name='Семестр C')
        self.teacher = make_teacher()

    def run_command(self):
        stdout = StringIO()
        call_command('check_constraints', stdout=stdout)
        return stdout.getvalue()

    def test_invalid_constraint_is_listed_and_fails(self):
        invalid = make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [8]},
            teacher=self.teacher,
        )
        valid = make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [1]},
            teacher=self.teacher,
        )
        stdout = StringIO()
        with self.assertRaises(CommandError) as caught:
            call_command('check_constraints', stdout=stdout)
        self.assertEqual(str(caught.exception), 'Некоректних обмежень: 1')
        lines = [
            line
            for line in stdout.getvalue().splitlines()
            if line.strip()
        ]
        self.assertEqual(len(lines), 1)
        fields = lines[0].split('\t')
        self.assertEqual(fields[0], str(invalid.id))
        self.assertEqual(fields[1], str(self.semester.id))
        self.assertEqual(fields[2], 'day_off')
        self.assertIn('"days"', fields[3])
        self.assertFalse(
            any(line.startswith(f'{valid.id}\t') for line in lines)
        )

    def test_all_valid_constraints_pass(self):
        make_constraint(
            self.semester, {'type': 'day_off', 'days': [2]}, teacher=self.teacher
        )
        make_constraint(
            self.semester, {'type': 'day_off', 'days': [3]}, teacher=self.teacher
        )
        stdout = self.run_command()
        self.assertIn('Усі обмеження коректні (2)', stdout)

    def test_inactive_invalid_constraint_is_listed(self):
        invalid = make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [9]},
            teacher=self.teacher,
            is_active=False,
        )
        stdout = StringIO()
        with self.assertRaises(CommandError):
            call_command('check_constraints', stdout=stdout)
        self.assertIn(
            f'{invalid.id}\t{self.semester.id}\tday_off\t',
            stdout.getvalue(),
        )
