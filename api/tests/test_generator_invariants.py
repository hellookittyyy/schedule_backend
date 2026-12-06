"""Invariant and regression tests for schedule generation through the HTTP API.

Every test posts to ``/api/generate-schedule/`` and inspects the stored
``Lesson`` rows.  The invariant tests cover the placement contract; the
``GeneratorKnownBugTests`` class guards the bugs fixed by plan 0002 phase 3.
"""

from collections import defaultdict
from datetime import date

from rest_framework import status

from api.models import Lesson, TimeSlot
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
    make_stream,
    make_study_plan,
    make_subject,
    make_teacher,
)

GENERATE_URL = '/api/generate-schedule/'

MONDAY = date(2026, 9, 7)
WEEK_START = date(2026, 9, 7)     # Monday
WEEK_END = date(2026, 9, 11)      # Friday
TWO_WEEKS_END = date(2026, 9, 18)  # Friday


def semester_config(periods=3):
    return {
        'time_schedule': [list(pair) for pair in DEFAULT_TIME_SCHEDULE[:periods]],
        'weekends': ['Saturday', 'Sunday'],
    }


def semester_with_slots(start=WEEK_START, end=WEEK_END, periods=3, **kwargs):
    semester = make_semester(start_date=start, end_date=end, config=semester_config(periods), **kwargs)
    semester.synchronize_slots()
    return semester


def placed_lessons(semester):
    return list(
        Lesson.objects.filter(study_plan__semester=semester, time_slot__isnull=False)
        .select_related('time_slot', 'room', 'study_plan')
        .prefetch_related('study_plan__stream__groups')
        .order_by('time_slot__date', 'time_slot__period_number')
    )


def audience_group_ids(plan):
    if plan.stream_id:
        return [group.id for group in plan.stream.groups.all()]
    return [plan.group_id]


def make_plan_set(semester, group, count, class_type_name='Семінар', amount=1, **kwargs):
    """Create ``count`` plans for one group with distinct subjects and teachers."""
    plans = []
    for index in range(count):
        plan = make_study_plan(
            semester,
            subject=make_subject(f'Предмет {class_type_name} {index}'),
            teacher=make_teacher(f'Викладач {class_type_name} {index}'),
            class_type=make_class_type(class_type_name),
            group=group,
            amount=amount,
            **kwargs,
        )
        plans.append(plan)
    return plans


class GeneratorInvariantTests(StaffAPITestCase):
    def generate(self, semester):
        return self.client.post(
            GENERATE_URL, {'semester_id': semester.pk}, format='json'
        )

    def assert_success(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['success'], True)
        return response.data

    def test_no_double_booking(self):
        semester = semester_with_slots(end=TWO_WEEKS_END)

        lecture_type = make_room_type('Лекційна')
        practice_type = make_room_type('Практична')
        make_room(title='Л-60', capacity=60, room_type=lecture_type)
        make_room(title='Л-30', capacity=30, room_type=lecture_type)
        make_room(title='П-25', capacity=25, room_type=practice_type)
        make_room(title='П-40', capacity=40, room_type=practice_type)

        group_a = make_group(name='Г-1', amount=20)
        group_b = make_group(name='Г-2', amount=25)
        stream = make_stream(name='Потік 1', groups=(group_a, group_b))

        teacher_1 = make_teacher(name='Т-1')
        teacher_2 = make_teacher(name='Т-2')
        teacher_3 = make_teacher(name='Т-3')

        make_study_plan(
            semester,
            subject=make_subject('Лекційний предмет'),
            teacher=teacher_1,
            class_type=make_class_type('Лекція'),
            stream=stream,
            amount=3,
        )
        make_study_plan(
            semester,
            subject=make_subject('Семінар А'),
            teacher=teacher_2,
            class_type=make_class_type('Семінар'),
            group=group_a,
            amount=4,
        )
        make_study_plan(
            semester,
            subject=make_subject('Семінар Б'),
            teacher=teacher_3,
            class_type=make_class_type('Семінар'),
            group=group_b,
            amount=4,
        )

        self.assert_success(self.generate(semester))

        lessons = placed_lessons(semester)
        self.assertEqual(len(lessons), 11)

        by_slot = defaultdict(list)
        for lesson in lessons:
            by_slot[lesson.time_slot_id].append(lesson)

        for items in by_slot.values():
            teacher_ids = [lesson.study_plan.teacher_id for lesson in items]
            self.assertEqual(len(teacher_ids), len(set(teacher_ids)))

            group_ids = []
            for lesson in items:
                group_ids.extend(audience_group_ids(lesson.study_plan))
            self.assertEqual(len(group_ids), len(set(group_ids)))

            room_ids = [lesson.room_id for lesson in items]
            self.assertNotIn(None, room_ids)
            self.assertEqual(len(room_ids), len(set(room_ids)))

    def test_locked_lesson_unchanged(self):
        semester = semester_with_slots()
        lecture_type = make_room_type('Лекційна')
        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)
        plan = make_study_plan(
            semester,
            subject=make_subject('Предмет'),
            teacher=make_teacher(),
            class_type=make_class_type('Лекція'),
            group=group,
            amount=2,
        )

        slot = TimeSlot.objects.filter(semester=semester).order_by('date', 'period_number').first()
        locked = make_lesson(plan, time_slot=slot, room=room, is_locked=True)
        locked_pk = locked.pk
        slot_id = locked.time_slot_id
        room_id = locked.room_id

        self.assert_success(self.generate(semester))

        locked = Lesson.objects.get(pk=locked_pk)
        self.assertEqual(locked.time_slot_id, slot_id)
        self.assertEqual(locked.room_id, room_id)
        self.assertTrue(locked.is_locked)

    def test_day_off_and_time_block(self):
        semester = semester_with_slots(end=TWO_WEEKS_END)

        lecture_type = make_room_type('Лекційна')
        practice_type = make_room_type('Практична')
        make_room(title='Л-40', capacity=40, room_type=lecture_type)
        make_room(title='П-30', capacity=30, room_type=practice_type)

        group_a = make_group(name='Г-А', amount=20)
        group_b = make_group(name='Г-Б', amount=20)
        teacher_1 = make_teacher(name='Т-1')
        teacher_2 = make_teacher(name='Т-2')

        plan_a = make_study_plan(
            semester,
            subject=make_subject('План А'),
            teacher=teacher_1,
            class_type=make_class_type('Семінар'),
            group=group_a,
            amount=3,
        )
        plan_b = make_study_plan(
            semester,
            subject=make_subject('План Б'),
            teacher=teacher_2,
            class_type=make_class_type('Семінар'),
            group=group_b,
            amount=3,
        )

        make_constraint(semester, {'type': 'day_off', 'days': [1]}, group=group_a)
        make_constraint(semester, {'type': 'time_block', 'value': {'2': [1]}}, teacher=teacher_2)

        self.assert_success(self.generate(semester))

        lessons_a = [lesson for lesson in placed_lessons(semester) if lesson.study_plan_id == plan_a.pk]
        lessons_b = [lesson for lesson in placed_lessons(semester) if lesson.study_plan_id == plan_b.pk]
        self.assertEqual(len(lessons_a), 3)
        self.assertEqual(len(lessons_b), 3)

        for lesson in lessons_a:
            self.assertNotEqual(lesson.time_slot.day_of_week, 1)
        for lesson in lessons_b:
            blocked = lesson.time_slot.day_of_week == 2 and lesson.time_slot.period_number == 1
            self.assertFalse(blocked)

    def test_group_daily_limit_scope_end_to_end(self):
        semester = semester_with_slots(start=MONDAY, end=MONDAY, periods=3)

        lecture_type = make_room_type('Лекційна')
        make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)
        make_plan_set(semester, group, 2, amount=1)
        make_constraint(
            semester,
            {'type': 'max_daily_lessons', 'value': 1},
            group=group,
        )

        response = self.generate(semester)

        self.assert_success(response)
        self.assertEqual(response.data['created'], 1)
        self.assertEqual(response.data['unassigned'], 1)
        lessons = placed_lessons(semester)
        self.assertEqual(len(lessons), 1)
        self.assertEqual(lessons[0].time_slot.date, MONDAY)

    def test_room_type_and_capacity(self):
        semester = semester_with_slots(end=TWO_WEEKS_END)

        lecture_type = make_room_type('Лекційна')
        practice_type = make_room_type('Практична')
        make_room(title='Л-60', capacity=60, room_type=lecture_type)
        make_room(title='П-25', capacity=25, room_type=practice_type)
        make_room(title='П-40', capacity=40, room_type=practice_type)

        group = make_group(amount=20)
        plan = make_study_plan(
            semester,
            subject=make_subject('Практика'),
            teacher=make_teacher(),
            class_type=make_class_type('Практика'),
            group=group,
            amount=3,
        )
        plan.required_room_type = practice_type
        plan.save()

        self.assert_success(self.generate(semester))

        lessons = [lesson for lesson in placed_lessons(semester) if lesson.study_plan_id == plan.pk]
        self.assertEqual(len(lessons), 3)
        for lesson in lessons:
            self.assertIsNotNone(lesson.room)
            self.assertEqual(lesson.room.room_type_id, practice_type.pk)
            self.assertGreaterEqual(lesson.room.capacity, group.amount)

    def test_chain_gap_1(self):
        semester = semester_with_slots()

        lecture_type = make_room_type('Лекційна')
        make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)

        leader = make_study_plan(
            semester,
            subject=make_subject('Лідер'),
            teacher=make_teacher(name='Т-1'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        follower = make_study_plan(
            semester,
            subject=make_subject('Послідовник'),
            teacher=make_teacher(name='Т-2'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader.pk,
                    'follower_plan_id': follower.pk,
                    'time_gap': 1,
                },
            },
        )

        self.assert_success(self.generate(semester))

        leader_lesson = Lesson.objects.get(study_plan=leader)
        follower_lesson = Lesson.objects.get(study_plan=follower)
        self.assertIsNotNone(leader_lesson.time_slot)
        self.assertIsNotNone(follower_lesson.time_slot)
        self.assertEqual(follower_lesson.time_slot.date, leader_lesson.time_slot.date)
        self.assertEqual(
            follower_lesson.time_slot.period_number,
            leader_lesson.time_slot.period_number + 1,
        )

    def test_chain_gap_2(self):
        semester = semester_with_slots()

        lecture_type = make_room_type('Лекційна')
        make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)

        leader = make_study_plan(
            semester,
            subject=make_subject('Лідер'),
            teacher=make_teacher(name='Т-1'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        follower = make_study_plan(
            semester,
            subject=make_subject('Послідовник'),
            teacher=make_teacher(name='Т-2'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader.pk,
                    'follower_plan_id': follower.pk,
                    'time_gap': 2,
                },
            },
        )

        self.assert_success(self.generate(semester))

        leader_lesson = Lesson.objects.get(study_plan=leader)
        follower_lesson = Lesson.objects.get(study_plan=follower)
        self.assertIsNotNone(leader_lesson.time_slot)
        self.assertIsNotNone(follower_lesson.time_slot)

        leader_slot = leader_lesson.time_slot
        follower_slot = follower_lesson.time_slot
        later_date = follower_slot.date > leader_slot.date
        same_date_beyond_gap = (
            follower_slot.date == leader_slot.date
            and follower_slot.period_number > leader_slot.period_number + 2
        )
        self.assertTrue(
            later_date or same_date_beyond_gap,
            f'follower at {follower_slot} does not follow leader at {leader_slot}',
        )

    def test_one_exam_per_group_per_day(self):
        semester = semester_with_slots(end=TWO_WEEKS_END)

        lecture_type = make_room_type('Лекційна')
        make_room(title='Л-60', capacity=60, room_type=lecture_type)
        group = make_group(amount=20)

        plan_1, plan_2 = make_plan_set(
            semester, group, 2, class_type_name='Екзамен', amount=2
        )

        self.assert_success(self.generate(semester))

        exam_lessons = [
            lesson
            for lesson in placed_lessons(semester)
            if lesson.study_plan_id in (plan_1.pk, plan_2.pk)
        ]
        self.assertEqual(len(exam_lessons), 4)

        per_date = defaultdict(int)
        for lesson in exam_lessons:
            per_date[lesson.time_slot.date] += 1
        for lesson_date, count in per_date.items():
            self.assertEqual(count, 1, f'{count} exams for the group on {lesson_date}')

    def test_every_plan_gets_amount_lessons(self):
        semester = semester_with_slots(end=TWO_WEEKS_END)

        lecture_type = make_room_type('Лекційна')
        practice_type = make_room_type('Практична')
        make_room(title='Л-60', capacity=60, room_type=lecture_type)
        make_room(title='П-40', capacity=40, room_type=practice_type)

        plans = []
        for index, amount in enumerate((3, 2, 4)):
            group = make_group(name=f'Г-{index}', amount=20)
            plans.append(
                make_study_plan(
                    semester,
                    subject=make_subject(f'Предмет {index}'),
                    teacher=make_teacher(name=f'Т-{index}'),
                    class_type=make_class_type('Семінар'),
                    group=group,
                    amount=amount,
                )
            )

        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        slot = TimeSlot.objects.filter(semester=semester).order_by('date', 'period_number').first()
        make_lesson(plans[0], time_slot=slot, room=room, is_locked=True)

        self.assert_success(self.generate(semester))

        for plan in plans:
            count = Lesson.objects.filter(study_plan=plan).count()
            self.assertEqual(count, plan.amount, f'plan {plan.pk} has {count} lessons')


class GeneratorKnownBugTests(StaffAPITestCase):
    """Regression tests for the bugs fixed in plan 0002 phase 3."""

    def generate(self, semester):
        return self.client.post(
            GENERATE_URL, {'semester_id': semester.pk}, format='json'
        )

    def assert_success(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['success'], True)
        return response.data

    def make_rooms(self, lecture_type):
        return [
            make_room(title='Л-30', capacity=30, room_type=lecture_type),
            make_room(title='Л-40', capacity=40, room_type=lecture_type),
        ]

    def test_bug_a_room_daily_limit_counts_once(self):
        semester = semester_with_slots(start=MONDAY, end=MONDAY, periods=3)

        lecture_type = make_room_type('Лекційна')
        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)
        plan = make_plan_set(semester, group, 1, class_type_name='Лекція', amount=3)[0]
        make_constraint(
            semester,
            {'type': 'max_daily_lessons', 'value': 2},
            room=room,
        )

        response = self.generate(semester)

        self.assert_success(response)
        self.assertEqual(response.data['created'], 2)
        self.assertEqual(response.data['unassigned'], 1)
        lessons = list(Lesson.objects.filter(study_plan=plan, time_slot__isnull=False))
        self.assertEqual(len(lessons), 2)
        for lesson in lessons:
            self.assertEqual(lesson.time_slot.date, MONDAY)

    def test_bug_b_unplaced_locked_lesson(self):
        semester = semester_with_slots(start=MONDAY, end=MONDAY, periods=3)

        lecture_type = make_room_type('Лекційна')
        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)
        locked_plan = make_study_plan(
            semester,
            subject=make_subject('Закріплений'),
            teacher=make_teacher(name='Т-1'),
            class_type=make_class_type('Лекція'),
            group=group,
            amount=2,
        )
        other_plan = make_study_plan(
            semester,
            subject=make_subject('Інший'),
            teacher=make_teacher(name='Т-2'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )

        third_slot = TimeSlot.objects.get(
            semester=semester, date=MONDAY, period_number=3
        )
        locked = make_lesson(locked_plan, time_slot=third_slot, room=room, is_locked=True)

        semester.configuration = semester_config(periods=2)
        semester.save()
        semester.synchronize_slots(force_delete=True)

        locked.refresh_from_db()
        self.assertIsNone(locked.time_slot_id)

        first_slot = TimeSlot.objects.filter(semester=semester).order_by('period_number').first()
        make_lesson(other_plan, time_slot=first_slot, room=room)

        response = self.generate(semester)

        self.assert_success(response)
        locked.refresh_from_db()
        self.assertIsNone(locked.time_slot_id)
        self.assertTrue(locked.is_locked)
        self.assertTrue(
            Lesson.objects.filter(study_plan=other_plan, time_slot__isnull=False).exists(),
            'generation did not place the second plan',
        )

    def test_bug_c_no_available_slots_400(self):
        semester = semester_with_slots()

        lecture_type = make_room_type('Лекційна')
        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)
        plan = make_study_plan(
            semester,
            subject=make_subject('Предмет'),
            teacher=make_teacher(),
            class_type=make_class_type('Лекція'),
            group=group,
            amount=1,
        )
        slot = TimeSlot.objects.filter(semester=semester).order_by('date', 'period_number').first()
        lesson = make_lesson(plan, time_slot=slot, room=room)

        TimeSlot.objects.filter(semester=semester).update(is_available=False)

        response = self.generate(semester)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['code'], 'no_time_slots')
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())

    def test_bug_c_no_plans_400(self):
        semester = semester_with_slots()

        response = self.generate(semester)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['code'], 'no_study_plans')

    def test_bug_e_follower_follows_all_leaders(self):
        # leader_2's only lesson is locked into the last slot, so no slot can
        # follow it; the follower therefore has to stay unplaced.
        semester = semester_with_slots()

        lecture_type = make_room_type('Лекційна')
        rooms = self.make_rooms(lecture_type)
        group = make_group(amount=20)

        leader_1 = make_study_plan(
            semester,
            subject=make_subject('Лідер 1'),
            teacher=make_teacher(name='Т-1'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        leader_2 = make_study_plan(
            semester,
            subject=make_subject('Лідер 2'),
            teacher=make_teacher(name='Т-2'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        follower = make_study_plan(
            semester,
            subject=make_subject('Послідовник'),
            teacher=make_teacher(name='Т-3'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )

        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader_1.pk,
                    'follower_plan_id': follower.pk,
                    'time_gap': 2,
                },
            },
        )
        last_slot = TimeSlot.objects.filter(semester=semester).order_by(
            '-date', '-period_number'
        ).first()
        make_lesson(leader_2, time_slot=last_slot, room=rooms[0], is_locked=True)

        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader_2.pk,
                    'follower_plan_id': follower.pk,
                    'time_gap': 2,
                },
            },
        )

        response = self.generate(semester)

        self.assert_success(response)
        follower_lessons = list(Lesson.objects.filter(study_plan=follower))
        self.assertTrue(follower_lessons)
        self.assertTrue(
            all(lesson.time_slot_id is None for lesson in follower_lessons),
            'follower was placed although not every leader chain can be satisfied',
        )

    def test_bug_f_missing_time_gap_400(self):
        semester = semester_with_slots()

        lecture_type = make_room_type('Лекційна')
        room = make_room(title='Л-30', capacity=30, room_type=lecture_type)
        group = make_group(amount=20)

        leader = make_study_plan(
            semester,
            subject=make_subject('Лідер'),
            teacher=make_teacher(name='Т-1'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        follower = make_study_plan(
            semester,
            subject=make_subject('Послідовник'),
            teacher=make_teacher(name='Т-2'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        other_plan = make_study_plan(
            semester,
            subject=make_subject('Інший'),
            teacher=make_teacher(name='Т-3'),
            class_type=make_class_type('Семінар'),
            group=group,
            amount=1,
        )
        make_constraint(
            semester,
            {
                'type': 'sequential_lessons',
                'value': {
                    'leader_plan_id': leader.pk,
                    'follower_plan_id': follower.pk,
                },
            },
        )

        slot = TimeSlot.objects.filter(semester=semester).order_by('date', 'period_number').first()
        unlocked = make_lesson(other_plan, time_slot=slot, room=room)

        response = self.generate(semester)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['code'], 'invalid_constraint')
        self.assertTrue(Lesson.objects.filter(pk=unlocked.pk).exists())
