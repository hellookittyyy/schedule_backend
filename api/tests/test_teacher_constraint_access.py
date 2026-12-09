"""Teachers may edit their own availability and preferences (plan 0013 T2)."""

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from api.models import SemesterConstraint
from api.tests.factories import (
    make_constraint,
    make_group,
    make_semester,
    make_teacher,
)

URL = '/api/semester_constraints/'

User = get_user_model()


class TeacherConstraintAccessTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester(name='Семестр доступу')
        self.teacher = make_teacher(name='Свій С. С.')
        self.other_teacher = make_teacher(name='Чужий Ч. Ч.')
        self.teacher_user = User.objects.create_user('teacher1', password='pw')
        self.teacher.user = self.teacher_user
        self.teacher.save()
        self.other_user = User.objects.create_user('teacher2', password='pw')
        self.other_teacher.user = self.other_user
        self.other_teacher.save()
        self.staff_user = User.objects.create_user('staff', password='pw', is_staff=True)
        self.plain_user = User.objects.create_user('plain', password='pw')

    def payload(self, teacher=None, configuration=None, **extra):
        data = {
            'semester': self.semester.id,
            'teacher': (teacher or self.teacher).id,
            'configuration': configuration or {'type': 'time_block', 'value': {'1': [2]}},
        }
        data.update(extra)
        return data

    def as_teacher(self):
        self.client.force_authenticate(self.teacher_user)

    def test_teacher_creates_own_availability_constraints(self):
        self.as_teacher()
        configurations = [
            {'type': 'unwanted_time', 'value': {'1': [1], '5': [5, 6]}},
            {'type': 'time_block', 'value': {'1': [2]}},
            {'type': 'day_off', 'days': [1, 5]},
        ]
        for configuration in configurations:
            with self.subTest(type=configuration['type']):
                response = self.client.post(
                    URL, self.payload(configuration=configuration), format='json'
                )
                self.assertEqual(
                    response.status_code, status.HTTP_201_CREATED, response.content
                )
                self.assertEqual(response.json()['teacher'], self.teacher.id)
                self.assertEqual(
                    response.json()['configuration']['type'], configuration['type']
                )
        self.assertEqual(SemesterConstraint.objects.filter(teacher=self.teacher).count(), 3)

    def test_teacher_cannot_write_outside_own_availability(self):
        self.as_teacher()
        group = make_group()
        cases = [
            (
                'other type for self',
                self.payload(configuration={'type': 'max_daily_lessons', 'value': 3}),
            ),
            (
                'other teacher',
                self.payload(
                    teacher=self.other_teacher,
                    configuration={'type': 'unwanted_time', 'value': {'1': [1]}},
                ),
            ),
            (
                'own with group',
                self.payload(
                    configuration={'type': 'unwanted_time', 'value': {'1': [1]}},
                    group=group.id,
                ),
            ),
        ]
        for name, payload in cases:
            with self.subTest(name):
                response = self.client.post(URL, payload, format='json')
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.content
                )
        self.assertFalse(SemesterConstraint.objects.exists())

    def test_teacher_updates_and_deletes_only_own_availability(self):
        own = make_constraint(
            self.semester,
            {'type': 'time_block', 'value': {'1': [2]}},
            teacher=self.teacher,
        )
        staff_max_daily = make_constraint(
            self.semester,
            {'type': 'max_daily_lessons', 'value': 3},
            teacher=self.teacher,
        )
        other = make_constraint(
            self.semester,
            {'type': 'time_block', 'value': {'2': [3]}},
            teacher=self.other_teacher,
        )
        self.as_teacher()

        response = self.client.put(
            f'{URL}{own.id}/',
            self.payload(
                configuration={'type': 'unwanted_time', 'value': {'2': [2]}},
                is_active=False,
            ),
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        own.refresh_from_db()
        self.assertEqual(own.configuration['type'], 'unwanted_time')
        self.assertFalse(own.is_active)

        response = self.client.put(
            f'{URL}{staff_max_daily.id}/',
            self.payload(
                configuration={'type': 'max_daily_lessons', 'value': 2},
                is_active=True,
            ),
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        staff_max_daily.refresh_from_db()
        self.assertEqual(staff_max_daily.configuration, {'type': 'max_daily_lessons', 'value': 3})

        response = self.client.delete(f'{URL}{own.id}/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
        self.assertFalse(SemesterConstraint.objects.filter(pk=own.pk).exists())

        response = self.client.delete(f'{URL}{other.id}/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertTrue(SemesterConstraint.objects.filter(pk=other.pk).exists())

    def test_teacher_patch_requires_full_payload(self):
        own = make_constraint(
            self.semester,
            {'type': 'time_block', 'value': {'1': [2]}},
            teacher=self.teacher,
        )
        self.as_teacher()
        response = self.client.patch(
            f'{URL}{own.id}/', {'is_active': False}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        own.refresh_from_db()
        self.assertTrue(own.is_active)

    def test_plain_and_anonymous_users_and_staff(self):
        response = self.client.post(
            URL, self.payload(configuration={'type': 'day_off', 'days': [1]}), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED, response.content)
        self.assertEqual(response.json()['code'], 'not_authenticated')

        self.client.force_authenticate(self.plain_user)
        response = self.client.post(
            URL, self.payload(configuration={'type': 'day_off', 'days': [1]}), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)

        self.client.force_authenticate(self.staff_user)
        response = self.client.post(
            URL, self.payload(configuration={'type': 'day_off', 'days': [1]}), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        created = response.json()['id']
        response = self.client.delete(f'{URL}{created}/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)

    def test_anonymous_can_list_constraints(self):
        make_constraint(
            self.semester,
            {'type': 'day_off', 'days': [1]},
            teacher=self.teacher,
        )
        response = self.client.get(URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(len(response.json()), 1)

    def test_teacher_cannot_delete_staff_made_lesson_cap(self):
        staff_max_daily = make_constraint(
            self.semester,
            {'type': 'max_daily_lessons', 'value': 3},
            teacher=self.teacher,
        )
        self.as_teacher()
        response = self.client.delete(f'{URL}{staff_max_daily.id}/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertTrue(SemesterConstraint.objects.filter(pk=staff_max_daily.pk).exists())

    def test_teacher_cannot_rewrite_staff_made_lesson_cap_with_own_payload(self):
        staff_max_daily = make_constraint(
            self.semester,
            {'type': 'max_daily_lessons', 'value': 3},
            teacher=self.teacher,
        )
        self.as_teacher()
        response = self.client.put(
            f'{URL}{staff_max_daily.id}/',
            self.payload(
                configuration={'type': 'unwanted_time', 'value': {'1': [1]}},
                is_active=True,
            ),
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        staff_max_daily.refresh_from_db()
        self.assertEqual(staff_max_daily.configuration, {'type': 'max_daily_lessons', 'value': 3})

    def test_teacher_cannot_delete_group_scoped_time_block(self):
        group = make_group()
        group_block = make_constraint(
            self.semester,
            {'type': 'time_block', 'value': {'1': [2]}},
            teacher=self.teacher,
            group=group,
        )
        self.as_teacher()
        response = self.client.delete(f'{URL}{group_block.id}/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertTrue(SemesterConstraint.objects.filter(pk=group_block.pk).exists())
