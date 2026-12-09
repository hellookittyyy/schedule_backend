"""Login and /me report the account role; teachers may sign in."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from api.models import Teacher

User = get_user_model()

USER_KEYS = {'id', 'username', 'is_staff', 'role', 'teacher_id', 'teacher_name'}


class AuthRoleTests(APITestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def login(self, username, password='pw'):
        return self.client.post(
            reverse('auth-login'),
            {'username': username, 'password': password},
            format='json',
        )

    def test_teacher_can_log_in_and_gets_role(self):
        user = User.objects.create_user('teacher1', password='pw', is_staff=False)
        teacher = Teacher.objects.create(name='Іваненко І. І.', user=user)

        response = self.login('teacher1')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertTrue(body['token'])
        self.assertEqual(body['user']['role'], 'teacher')
        self.assertEqual(body['user']['teacher_id'], teacher.id)
        self.assertEqual(body['user']['teacher_name'], teacher.name)
        self.assertIs(body['user']['is_staff'], False)

    def test_plain_user_is_rejected_without_token(self):
        user = User.objects.create_user('plain', password='pw', is_staff=False)

        response = self.login('plain')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertEqual(response.json()['code'], 'not_staff')
        self.assertEqual(response.json()['detail'], 'Обліковий запис не має доступу до системи')
        self.assertFalse(Token.objects.filter(user=user).exists())

    def test_staff_login_returns_admin_role_without_teacher(self):
        User.objects.create_user('admin', password='pw', is_staff=True)

        response = self.login('admin')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        user_data = response.json()['user']
        self.assertEqual(user_data['role'], 'admin')
        self.assertIsNone(user_data['teacher_id'])
        self.assertIsNone(user_data['teacher_name'])
        self.assertIs(user_data['is_staff'], True)
        self.assertEqual(set(user_data), USER_KEYS)

    def test_staff_linked_to_teacher_keeps_admin_role(self):
        user = User.objects.create_user('admin2', password='pw', is_staff=True)
        teacher = Teacher.objects.create(name='Петренко П. П.', user=user)

        response = self.login('admin2')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()['user']
        self.assertEqual(body['role'], 'admin')
        self.assertEqual(body['teacher_id'], teacher.id)

    def test_me_reports_teacher_role(self):
        user = User.objects.create_user('teacher2', password='pw', is_staff=False)
        teacher = Teacher.objects.create(name='Сидоренко С. С.', user=user)
        token = self.login('teacher2').json()['token']

        response = self.client.get(reverse('auth-me'), HTTP_AUTHORIZATION=f'Token {token}')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()['role'], 'teacher')
        self.assertEqual(response.json()['teacher_id'], teacher.id)

    def test_teacher_can_read_lessons_but_not_write_rooms(self):
        user = User.objects.create_user('teacher3', password='pw', is_staff=False)
        teacher = Teacher.objects.create(name='Коваленко К. К.', user=user)
        token = self.login('teacher3').json()['token']
        auth = f'Token {token}'

        lessons = self.client.get(
            reverse('lesson-list') + f'?teacher_id={teacher.id}',
            HTTP_AUTHORIZATION=auth,
        )
        self.assertEqual(lessons.status_code, status.HTTP_200_OK, lessons.content)

        room = self.client.post(
            reverse('room-list'),
            {'title': '301'},
            format='json',
            HTTP_AUTHORIZATION=auth,
        )
        self.assertEqual(room.status_code, status.HTTP_403_FORBIDDEN, room.content)
