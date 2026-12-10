"""Tests for the schedule version API."""

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from api.models import GenerationRun, Lesson, ScheduleVersion
from api.services.versions import create_version
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    make_lesson,
    make_room,
    make_semester,
    make_study_plan,
)

User = get_user_model()

LIST_URL = reverse("schedule_version-list")


class VersionAPISetup(StaffAPITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester()
        self.semester.synchronize_slots()
        self.slots = list(
            self.semester.timeslots.order_by("date", "period_number")[:4]
        )
        self.room = make_room()
        self.plan_a = make_study_plan(self.semester)
        self.plan_b = make_study_plan(self.semester)
        make_lesson(self.plan_a, self.slots[0], self.room)
        make_lesson(self.plan_b, self.slots[1], self.room)
        self.version = create_version(self.semester, source="manual", comment="перша")

    def detail_url(self, name, version=None):
        return reverse(name, args=[(version or self.version).pk])

    def payload(self):
        return {"semester_id": self.semester.pk, "comment": "Ручна"}


class VersionAccessTests(VersionAPISetup):
    def test_anonymous_gets_401_on_every_route(self):
        requests = [
            ("get", LIST_URL, None),
            ("get", self.detail_url("schedule_version-detail"), None),
            ("post", LIST_URL, self.payload()),
            ("post", self.detail_url("schedule_version-publish"), None),
            ("post", self.detail_url("schedule_version-restore"), None),
            ("get", self.detail_url("schedule_version-compare") + "?with=1", None),
        ]
        self.client.force_authenticate(None)
        for method, url, data in requests:
            with self.subTest(url=url, method=method):
                response = getattr(self.client, method)(url, data or {}, format="json")
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
                self.assertEqual(response.json()["code"], "not_authenticated")

    def test_non_staff_gets_403_on_every_route(self):
        plain = User.objects.create_user("plain", password="pw", is_staff=False)
        self.client.force_authenticate(plain)
        requests = [
            ("get", LIST_URL, None),
            ("get", self.detail_url("schedule_version-detail"), None),
            ("post", LIST_URL, self.payload()),
            ("post", self.detail_url("schedule_version-publish"), None),
            ("post", self.detail_url("schedule_version-restore"), None),
            ("get", self.detail_url("schedule_version-compare") + "?with=1", None),
        ]
        for method, url, data in requests:
            with self.subTest(url=url, method=method):
                response = getattr(self.client, method)(url, data or {}, format="json")
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
                self.assertEqual(response.json()["code"], "permission_denied")


class VersionListTests(VersionAPISetup):
    def test_list_is_newest_first_with_lesson_count(self):
        create_version(self.semester, source="manual", comment="друга")

        response = self.client.get(LIST_URL, {"semester": self.semester.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual([row["number"] for row in data], [2, 1])
        self.assertEqual(data[0]["lesson_count"], 2)
        self.assertNotIn("lessons", data[0])

    def test_semester_required(self):
        for params in ({}, {"semester": "abc"}):
            with self.subTest(params=params):
                response = self.client.get(LIST_URL, params)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.json()["code"], "semester_required")

    def test_list_rejects_non_numeric_semester(self):
        response = self.client.get(LIST_URL, {"semester": "\u00b2"})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "semester_required")


class VersionCreateTests(VersionAPISetup):
    def test_create_manual_version(self):
        response = self.client.post(LIST_URL, self.payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        data = response.json()
        self.assertEqual(data["source"], "manual")
        self.assertEqual(data["comment"], "Ручна")
        self.assertEqual(data["number"], 2)
        created = ScheduleVersion.objects.get(pk=data["id"])
        self.assertEqual(data["lesson_count"], len(created.lessons))
        self.assertEqual(created.created_by, self.staff_user)
        self.assertNotIn("lessons", data)

    def test_unknown_semester_is_404(self):
        response = self.client.post(
            LIST_URL, {"semester_id": 999999}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()["code"], "not_found")

    def test_missing_semester_is_400(self):
        response = self.client.post(LIST_URL, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "semester_required")


class VersionPublishTests(VersionAPISetup):
    def test_publish_sets_flag_and_unpublishes_previous(self):
        first = self.version
        response = self.client.post(
            self.detail_url("schedule_version-publish", first)
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["published"], 2)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["room_cleared"], 0)
        first.refresh_from_db()
        self.assertTrue(first.is_published)
        self.assertIsNotNone(first.published_at)

        second = create_version(self.semester, source="manual", comment="друга")
        response = self.client.post(
            self.detail_url("schedule_version-publish", second)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_published)
        self.assertTrue(second.is_published)
        self.assertEqual(
            ScheduleVersion.objects.filter(
                semester=self.semester, is_published=True
            ).count(),
            1,
        )


class VersionRestoreTests(VersionAPISetup):
    def test_restore_rewrites_lessons(self):
        Lesson.objects.filter(study_plan__semester=self.semester).delete()

        response = self.client.post(
            self.detail_url("schedule_version-restore")
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(set(data), {"restored", "skipped", "room_cleared"})
        self.assertEqual(data["restored"], 2)
        self.assertEqual(
            Lesson.objects.filter(study_plan__semester=self.semester).count(), 2
        )

    def test_restore_with_active_run_is_409(self):
        GenerationRun.objects.create(
            semester=self.semester,
            status=GenerationRun.Status.RUNNING,
            heartbeat_at=timezone.now(),
        )

        response = self.client.post(
            self.detail_url("schedule_version-restore")
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        data = response.json()
        self.assertEqual(data["code"], "generation_running")
        self.assertIn("run", data)


class VersionCompareTests(VersionAPISetup):
    def test_compare_returns_differences(self):
        other = create_version(self.semester, source="manual", comment="друга")

        response = self.client.get(
            self.detail_url("schedule_version-compare", self.version),
            {"with": other.pk},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["a"], self.version.pk)
        self.assertEqual(data["b"], other.pk)
        self.assertIn("moved", data)
        self.assertIn("unchanged", data)
        self.assertIn("unplaced_delta", data)
        self.assertEqual(set(data["penalty"]), {"a", "b"})

    def test_invalid_compare_targets_are_400(self):
        other_semester = make_semester(name="Інший")
        foreign = ScheduleVersion.objects.create(
            semester=other_semester,
            number=1,
            source="manual",
            metrics={},
            lessons=[],
        )
        urls = [
            self.detail_url("schedule_version-compare"),
            self.detail_url("schedule_version-compare") + "?with=abc",
            self.detail_url("schedule_version-compare") + "?with=999999",
            self.detail_url("schedule_version-compare") + f"?with={foreign.pk}",
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.json()["code"], "invalid_compare")

    def test_compare_with_initial_version_has_no_penalty(self):
        initial = ScheduleVersion.objects.create(
            semester=self.semester,
            number=50,
            source="initial",
            metrics={},
            lessons=[],
        )

        response = self.client.get(
            self.detail_url("schedule_version-compare", self.version),
            {"with": initial.pk},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.json()["penalty"]["b"])

        response = self.client.get(
            self.detail_url("schedule_version-compare", initial),
            {"with": self.version.pk},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.json()["penalty"]["a"])

    def test_compare_rejects_non_numeric_with(self):
        response = self.client.get(
            self.detail_url("schedule_version-compare", self.version),
            {"with": "\u00b2"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["code"], "invalid_compare")
