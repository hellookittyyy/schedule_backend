"""Role derivation from user accounts and linked teacher profiles."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase

from api.models import Teacher
from api.roles import ADMIN, TEACHER, role_of, teacher_of

User = get_user_model()


class RoleOfTests(TestCase):
    def test_staff_user_is_admin_without_teacher_profile(self):
        user = User.objects.create_user('staff', password='pw', is_staff=True)

        self.assertEqual(role_of(user), ADMIN)
        self.assertIsNone(teacher_of(user))

    def test_plain_user_has_no_role(self):
        user = User.objects.create_user('plain', password='pw', is_staff=False)

        self.assertIsNone(role_of(user))
        self.assertIsNone(teacher_of(user))

    def test_user_linked_to_teacher_is_teacher(self):
        user = User.objects.create_user('teacher', password='pw')
        teacher = Teacher.objects.create(name='Іваненко Іван', user=user)

        self.assertEqual(role_of(user), TEACHER)
        self.assertEqual(teacher_of(user), teacher)

    def test_staff_user_linked_to_teacher_stays_admin(self):
        user = User.objects.create_user('staff_teacher', password='pw', is_staff=True)
        teacher = Teacher.objects.create(name='Петренко Петро', user=user)

        self.assertEqual(role_of(user), ADMIN)
        self.assertEqual(teacher_of(user), teacher)

    def test_anonymous_user_has_no_role(self):
        user = AnonymousUser()

        self.assertIsNone(role_of(user))
        self.assertIsNone(teacher_of(user))

    def test_none_user_has_no_role(self):
        self.assertIsNone(role_of(None))
        self.assertIsNone(teacher_of(None))

    def test_deleting_user_keeps_teacher_and_clears_link(self):
        user = User.objects.create_user('deleted', password='pw')
        teacher = Teacher.objects.create(name='Сидоренко Сидір', user=user)

        user.delete()
        teacher.refresh_from_db()

        self.assertTrue(Teacher.objects.filter(pk=teacher.pk).exists())
        self.assertIsNone(teacher.user)
