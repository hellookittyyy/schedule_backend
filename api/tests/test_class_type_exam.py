"""The class type exam flag drives the generator instead of the type name."""

from django.test import TestCase
from rest_framework.test import APITestCase

from api.models import ClassType
from api.services.scheduling.django_adapter import build_snapshot
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    make_class_type,
    make_lesson,
    make_semester,
    make_study_plan,
)

CLASS_TYPES_URL = '/api/class_types/'
LESSONS_URL = '/api/lessons/'


class ClassTypeExamSnapshotTests(TestCase):
    def make_semester_with_slots(self):
        semester = make_semester()
        semester.synchronize_slots()
        return semester

    def test_exam_flag_true_reaches_snapshot(self):
        semester = self.make_semester_with_slots()
        class_type = make_class_type(name='Підсумковий контроль')
        class_type.is_exam = True
        class_type.save()
        make_study_plan(semester, class_type=class_type)

        self.assertIs(build_snapshot(semester).plans[0].is_exam, True)

    def test_exam_name_without_flag_is_not_an_exam(self):
        semester = self.make_semester_with_slots()
        class_type = make_class_type(name='Exam review')
        make_study_plan(semester, class_type=class_type)

        self.assertIs(build_snapshot(semester).plans[0].is_exam, False)


class ClassTypeExamAnonymousAPITests(APITestCase):
    def test_class_type_list_exposes_is_exam(self):
        make_class_type(name='Лекція')

        response = self.client.get(CLASS_TYPES_URL)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data)
        for item in response.data:
            self.assertIn('is_exam', item)

    def test_anonymous_patch_is_rejected(self):
        class_type = make_class_type(name='Лекція')

        response = self.client.patch(
            f'{CLASS_TYPES_URL}{class_type.id}/', {'is_exam': True}, format='json'
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(ClassType.objects.get(pk=class_type.pk).is_exam)


class ClassTypeExamStaffAPITests(StaffAPITestCase):
    def test_staff_can_toggle_is_exam(self):
        class_type = make_class_type(name='Підсумковий контроль')

        response = self.client.patch(
            f'{CLASS_TYPES_URL}{class_type.id}/', {'is_exam': True}, format='json'
        )

        self.assertEqual(response.status_code, 200)
        self.assertIs(ClassType.objects.get(pk=class_type.pk).is_exam, True)


class ClassTypeExamLessonDetailsTests(StaffAPITestCase):
    def test_lesson_details_expose_class_type_exam_flag(self):
        semester = make_semester()
        semester.synchronize_slots()
        slots = list(semester.timeslots.order_by('date', 'period_number'))

        exam_type = make_class_type(name='Підсумковий контроль')
        exam_type.is_exam = True
        exam_type.save()
        exam_plan = make_study_plan(semester, class_type=exam_type)
        make_lesson(exam_plan, time_slot=slots[0])

        regular_type = make_class_type(name='Практична')
        regular_plan = make_study_plan(semester, class_type=regular_type)
        make_lesson(regular_plan, time_slot=slots[1])

        response = self.client.get(LESSONS_URL, {'semester': semester.id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)
        flags = {
            item['study_plan']: item['study_plan_details']['is_exam']
            for item in response.data
        }
        self.assertIs(flags[exam_plan.id], True)
        self.assertIs(flags[regular_plan.id], False)
