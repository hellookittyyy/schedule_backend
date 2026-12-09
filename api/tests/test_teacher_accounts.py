"""Staff create and delete a teacher's sign-in account."""

from django.contrib.auth import authenticate, get_user_model
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from api.models import Teacher

User = get_user_model()

STRONG = "Rozklad-2026-strong"


class TeacherAccountTests(APITestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.staff = User.objects.create_user("admin", password="pw", is_staff=True)
        self.teacher = Teacher.objects.create(name="Іваненко Іван")
        self.url = reverse("teacher-account", args=[self.teacher.pk])

    def as_staff(self):
        token, _ = Token.objects.get_or_create(user=self.staff)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def as_user(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def test_staff_creates_account(self):
        self.as_staff()

        response = self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.json(), {"username": "ivanenko"})
        user = User.objects.get(username="ivanenko")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.user_id, user.pk)
        self.assertEqual(authenticate(username="ivanenko", password=STRONG), user)
        self.assertFalse(user.is_staff)

    def test_second_account_is_rejected(self):
        self.as_staff()
        first = self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.content)

        response = self.client.post(self.url, {"username": "other", "password": STRONG}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.content)
        self.assertEqual(response.json()["code"], "account_exists")
        self.assertEqual(User.objects.filter(teacher_profile=self.teacher).count(), 1)
        self.assertFalse(User.objects.filter(username="other").exists())

    def test_username_taken_case_insensitively(self):
        User.objects.create_user("Ivanenko", password="pw")
        self.as_staff()

        response = self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        body = response.json()
        self.assertEqual(body["code"], "invalid_account")
        self.assertEqual(body["errors"][0]["field"], "username")
        self.assertEqual(body["errors"][0]["detail"], "Такий логін уже зайнятий")
        self.teacher.refresh_from_db()
        self.assertIsNone(self.teacher.user_id)

    def test_weak_password_is_rejected(self):
        self.as_staff()

        response = self.client.post(self.url, {"username": "ivanenko", "password": "123"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        body = response.json()
        self.assertEqual(body["code"], "invalid_account")
        self.assertEqual(len(body["errors"]), 1)
        self.assertEqual(body["errors"][0]["field"], "password")
        self.assertIn("Пароль", body["errors"][0]["detail"])
        self.assertFalse(User.objects.filter(username="ivanenko").exists())

    def test_empty_fields_report_both_errors(self):
        self.as_staff()

        response = self.client.post(self.url, {"username": "  ", "password": ""}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        fields = [error["field"] for error in response.json()["errors"]]
        self.assertEqual(fields, ["username", "password"])

    def test_non_object_body_is_invalid_account(self):
        self.as_staff()

        response = self.client.post(self.url, [], format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertEqual(response.json()["code"], "invalid_account")
        self.assertFalse(User.objects.filter(username="").exists())

    def test_only_staff_may_manage_accounts(self):
        plain = User.objects.create_user("plain", password="pw")
        teacher_user = User.objects.create_user("teacher1", password="pw")
        Teacher.objects.create(name="Петренко Петро", user=teacher_user)

        for user in (plain, teacher_user):
            self.as_user(user)
            created = self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")
            deleted = self.client.delete(self.url)
            self.assertEqual(created.status_code, status.HTTP_403_FORBIDDEN, created.content)
            self.assertEqual(deleted.status_code, status.HTTP_403_FORBIDDEN, deleted.content)

        self.client.credentials()
        anonymous_post = self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")
        anonymous_delete = self.client.delete(self.url)
        self.assertEqual(anonymous_post.status_code, status.HTTP_401_UNAUTHORIZED, anonymous_post.content)
        self.assertEqual(anonymous_delete.status_code, status.HTTP_401_UNAUTHORIZED, anonymous_delete.content)
        self.assertFalse(User.objects.filter(username="ivanenko").exists())

    def test_staff_deletes_account_and_token_stops_working(self):
        self.as_staff()
        self.client.post(self.url, {"username": "ivanenko", "password": STRONG}, format="json")
        self.teacher.refresh_from_db()
        teacher_user = self.teacher.user
        token, _ = Token.objects.get_or_create(user=teacher_user)

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
        self.assertFalse(User.objects.filter(pk=teacher_user.pk).exists())
        self.teacher.refresh_from_db()
        self.assertIsNone(self.teacher.user_id)
        self.assertTrue(Teacher.objects.filter(pk=self.teacher.pk).exists())

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        me = self.client.get(reverse("auth-me"))
        self.assertEqual(me.status_code, status.HTTP_401_UNAUTHORIZED, me.content)
        self.assertFalse(Token.objects.filter(key=token.key).exists())

    def test_delete_without_account_is_not_found(self):
        self.as_staff()

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)
        self.assertEqual(response.json()["code"], "not_found")

    def test_delete_refuses_a_staff_account(self):
        staff_user = User.objects.create_user("head", password="pw", is_staff=True)
        self.teacher.user = staff_user
        self.teacher.save(update_fields=["user"])
        self.as_staff()

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.content)
        self.assertEqual(response.json()["code"], "staff_account")
        self.assertTrue(User.objects.filter(pk=staff_user.pk).exists())
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.user_id, staff_user.pk)

    def test_account_username_visible_only_to_staff(self):
        teacher_user = User.objects.create_user("ivanenko", password="pw")
        linked = Teacher.objects.create(name="Коваленко Олена", user=teacher_user)
        list_url = reverse("teacher-list")
        detail_url = reverse("teacher-detail", args=[self.teacher.pk])

        anonymous = self.client.get(list_url)
        self.assertEqual(anonymous.status_code, status.HTTP_200_OK, anonymous.content)
        for item in anonymous.json():
            self.assertNotIn("account_username", item)

        plain = User.objects.create_user("plain", password="pw")
        self.as_user(plain)
        plain_list = self.client.get(list_url)
        self.assertEqual(plain_list.status_code, status.HTTP_200_OK, plain_list.content)
        for item in plain_list.json():
            self.assertNotIn("account_username", item)

        self.as_staff()
        staff_list = self.client.get(list_url)
        self.assertEqual(staff_list.status_code, status.HTTP_200_OK, staff_list.content)
        usernames = {item["id"]: item["account_username"] for item in staff_list.json()}
        self.assertIn("account_username", next(iter(staff_list.json())))
        self.assertIsNone(usernames[self.teacher.pk])
        self.assertEqual(usernames[linked.pk], "ivanenko")

        self.client.credentials()
        anonymous_detail = self.client.get(detail_url)
        self.assertEqual(anonymous_detail.status_code, status.HTTP_200_OK, anonymous_detail.content)
        self.assertNotIn("account_username", anonymous_detail.json())

        self.as_staff()
        staff_detail = self.client.get(detail_url)
        self.assertEqual(staff_detail.status_code, status.HTTP_200_OK, staff_detail.content)
        self.assertIn("account_username", staff_detail.json())
