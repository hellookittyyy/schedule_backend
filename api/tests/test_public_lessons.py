"""Non-staff readers see the published schedule copy (plan 0014 Task 5)."""

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from api.models import Lesson, PublishedLesson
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

LESSONS_URL = '/api/lessons/'
User = get_user_model()


class PublicLessonTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.semester = make_semester()
        self.semester.synchronize_slots()
        self.slots = list(
            self.semester.timeslots.order_by('date', 'period_number')
        )

        self.group = make_group(name='КН-1')
        self.stream_group = make_group(name='КН-2')
        self.stream = make_stream(name='Потік публічний', groups=[self.stream_group])
        self.subject = make_subject(name='Алгебра публічна')
        self.teacher = make_teacher(name='Публічний І. І.', subjects=[self.subject])
        self.teacher2 = make_teacher(name='Потоковий П. П.')
        self.class_type = make_class_type(name='Лекція публічна')

        self.plan = make_study_plan(
            self.semester,
            subject=self.subject,
            teacher=self.teacher,
            class_type=self.class_type,
            group=self.group,
        )
        self.stream_plan = make_study_plan(
            self.semester,
            subject=self.subject,
            teacher=self.teacher2,
            class_type=self.class_type,
            stream=self.stream,
        )

        self.room = make_room(title='301')
        self.live = make_lesson(self.plan, time_slot=self.slots[0], room=self.room)
        self.live_stream = make_lesson(self.stream_plan, time_slot=self.slots[1])

        self.version = create_version(self.semester, source='manual')
        publish(self.version)

        self.published = PublishedLesson.objects.get(study_plan=self.plan)
        self.published_stream = PublishedLesson.objects.get(
            study_plan=self.stream_plan
        )

    def date_query(self, **extra):
        query = {
            'date_from': self.slots[0].date.isoformat(),
            'date_to': self.slots[-1].date.isoformat(),
        }
        query.update(extra)
        return query

    def staff_client(self):
        staff = User.objects.create_user('staff', password='pw', is_staff=True)
        self.client.force_authenticate(staff)

    def test_anonymous_list_reads_the_published_copy(self):
        response = self.client.get(
            LESSONS_URL, self.date_query(group_id=self.group.id)
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        row = response.data[0]
        self.assertEqual(row['id'], self.published.id)
        self.assertEqual(row['time_slot'], self.published.time_slot_id)
        self.assertEqual(row['room'], self.room.id)
        self.assertEqual(row['study_plan'], self.plan.id)

        # Moving the live lesson must not reach the public copy.
        self.live.time_slot = self.slots[2]
        self.live.room = None
        self.live.save()

        anonymous = self.client.get(
            LESSONS_URL, self.date_query(group_id=self.group.id)
        )
        self.assertEqual(anonymous.status_code, status.HTTP_200_OK)
        self.assertEqual(anonymous.data[0]['time_slot'], self.published.time_slot_id)

        self.staff_client()
        staff = self.client.get(LESSONS_URL, self.date_query(group_id=self.group.id))
        self.assertEqual(staff.status_code, status.HTTP_200_OK)
        self.assertEqual(staff.data[0]['id'], self.live.id)
        self.assertEqual(staff.data[0]['time_slot'], self.slots[2].id)

    def test_publishing_a_new_version_updates_the_public_copy(self):
        new_slot = self.slots[2]
        self.live.time_slot = new_slot
        self.live.room = None
        self.live.save()

        second = create_version(self.semester, source='manual')
        publish(second)

        response = self.client.get(
            LESSONS_URL, self.date_query(group_id=self.group.id)
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['time_slot'], new_slot.id)
        self.assertEqual(
            PublishedLesson.objects.get(study_plan=self.plan).time_slot_id,
            new_slot.id,
        )

    def test_anonymous_filters_use_published_rows(self):
        cases = [
            ({'for_group': self.stream_group.id}, {self.stream_plan.id}),
            ({'for_group': self.group.id}, {self.plan.id}),
            ({'teacher_id': self.teacher.id}, {self.plan.id}),
            ({'semester': self.semester.id}, {self.plan.id, self.stream_plan.id}),
        ]
        for query, expected in cases:
            with self.subTest(query=query):
                response = self.client.get(LESSONS_URL, query)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(
                    {row['study_plan'] for row in response.data}, expected
                )

        empty = self.client.get(LESSONS_URL, {'group_id': 999999})
        self.assertEqual(empty.status_code, status.HTTP_200_OK)
        self.assertEqual(empty.data, [])

    def test_slots_action_is_not_found_for_anonymous_readers(self):
        self.assertTrue(Lesson.objects.filter(pk=self.published.pk).exists())
        url = f'/api/lessons/{self.published.pk}/slots/'

        anonymous = self.client.get(url)
        self.assertEqual(anonymous.status_code, status.HTTP_404_NOT_FOUND)

        self.staff_client()
        staff = self.client.get(url)
        self.assertEqual(staff.status_code, status.HTTP_200_OK)

    def test_writes_stay_closed_and_unpublished_live_lessons_do_not_leak(self):
        anonymous_write = self.client.post(
            LESSONS_URL,
            {'study_plan': self.plan.id, 'time_slot': self.slots[0].id},
            format='json',
        )
        self.assertEqual(anonymous_write.status_code, status.HTTP_401_UNAUTHORIZED)

        unseen_plan = make_study_plan(
            self.semester,
            subject=self.subject,
            teacher=self.teacher,
            class_type=self.class_type,
            group=make_group(name='КН-3'),
        )
        unseen = make_lesson(unseen_plan, time_slot=self.slots[2])
        self.assertFalse(PublishedLesson.objects.filter(pk=unseen.pk).exists())

        unseen.time_slot = self.slots[3]
        unseen.save()

        listing = self.client.get(LESSONS_URL, self.date_query())
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertNotIn(unseen_plan.id, {row['study_plan'] for row in listing.data})

        detail = self.client.get(f'/api/lessons/{unseen.pk}/')
        self.assertEqual(detail.status_code, status.HTTP_404_NOT_FOUND)
