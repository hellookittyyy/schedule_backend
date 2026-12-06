"""Semester calendar rules: validation on save/sync and slot rebuild behaviour."""

from copy import deepcopy
from datetime import date, timedelta

from api.models import Lesson, Semester, TimeSlot
from api.tests.base import StaffAPITestCase
from api.tests.factories import (
    DEFAULT_TIME_SCHEDULE,
    make_class_type,
    make_group,
    make_lesson,
    make_room,
    make_room_type,
    make_semester,
    make_study_plan,
)

START = date(2026, 9, 1)   # Tuesday
END = date(2026, 9, 13)    # Sunday → 9 weekdays, 2 Saturdays, 2 Sundays
HOLIDAY = date(2026, 9, 2)  # Wednesday
THURSDAY_1 = date(2026, 9, 3)
THURSDAY_2 = date(2026, 9, 10)
SATURDAY = date(2026, 9, 5)
PERIODS = len(DEFAULT_TIME_SCHEDULE)

CREATE_URL = '/api/semesters/'
GENERATE_URL = '/api/generate-schedule/'


def base_config():
    return {
        'time_schedule': [list(pair) for pair in DEFAULT_TIME_SCHEDULE],
        'weekends': ['Saturday', 'Sunday'],
    }


def config_with(**overrides):
    config = base_config()
    config.update(overrides)
    return config


class SemesterCalendarTests(StaffAPITestCase):
    def create_semester(self, config, start=START, end=END, name='Календар'):
        response = self.client.post(
            CREATE_URL,
            {
                'name': name,
                'start_date': start.isoformat(),
                'end_date': end.isoformat(),
                'generation_config': config,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        return Semester.objects.get(pk=response.data['id'])

    def synchronised_semester(self, config=None, start=START, end=END):
        semester = make_semester(
            start_date=start, end_date=end, config=config or base_config()
        )
        semester.synchronize_slots()
        return semester

    def slots(self, semester):
        return TimeSlot.objects.filter(semester=semester)

    def slot_ids(self, semester):
        return set(self.slots(semester).values_list('id', flat=True))

    # --- create -----------------------------------------------------------

    def test_create_with_excluded_date_skips_only_that_date(self):
        semester = self.create_semester(config_with(dates_excluded=[HOLIDAY.isoformat()]))

        self.assertFalse(self.slots(semester).filter(date=HOLIDAY).exists())
        self.assertEqual(self.slots(semester).count(), (9 - 1) * PERIODS)
        self.assertEqual(
            set(self.slots(semester).values_list('date', flat=True).distinct()),
            {
                START + timedelta(days=offset)
                for offset in range((END - START).days + 1)
                if (START + timedelta(days=offset)).isoweekday() <= 5
                and START + timedelta(days=offset) != HOLIDAY
            },
        )

    def test_create_with_weekly_blocked_period(self):
        semester = self.create_semester(
            config_with(day_time_excluded={'Thursday': [2]})
        )

        slots = list(self.slots(semester))
        self.assertTrue(slots)
        blocked = [
            slot
            for slot in slots
            if slot.date.isoweekday() == 4 and slot.period_number == 2
        ]
        self.assertEqual({slot.date for slot in blocked}, {THURSDAY_1, THURSDAY_2})
        for slot in slots:
            expected_available = not (
                slot.date.isoweekday() == 4 and slot.period_number == 2
            )
            self.assertEqual(slot.is_available, expected_available, slot)

    def test_create_with_dated_blocked_period(self):
        semester = self.create_semester(
            config_with(date_time_excluded={THURSDAY_1.isoformat(): [1, 3]})
        )

        blocked = self.slots(semester).filter(is_available=False)
        self.assertEqual(
            set(blocked.values_list('date', 'period_number')),
            {(THURSDAY_1, 1), (THURSDAY_1, 3)},
        )
        self.assertEqual(self.slots(semester).count(), 9 * PERIODS)

    def test_create_with_included_working_saturday(self):
        semester = self.create_semester(
            config_with(dates_included=[SATURDAY.isoformat()])
        )

        saturday_slots = list(self.slots(semester).filter(date=SATURDAY))
        self.assertEqual(len(saturday_slots), PERIODS)
        self.assertTrue(all(slot.is_available for slot in saturday_slots))
        self.assertFalse(
            self.slots(semester).filter(date=date(2026, 9, 12)).exists()
        )
        self.assertEqual(self.slots(semester).count(), (9 + 1) * PERIODS)

    # --- patch: re-sync rules --------------------------------------------

    def test_patch_added_holiday_without_lessons_resyncs(self):
        semester = self.synchronised_semester()
        config = config_with(dates_excluded=[HOLIDAY.isoformat()])

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {'generation_config': config},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.content)
        semester.refresh_from_db()
        self.assertEqual(semester.configuration.get('dates_excluded'), [HOLIDAY.isoformat()])
        self.assertFalse(self.slots(semester).filter(date=HOLIDAY).exists())
        self.assertEqual(self.slots(semester).count(), (9 - 1) * PERIODS)

    def test_patch_invalid_config_without_lessons_returns_400(self):
        semester = self.synchronised_semester()
        config_before = deepcopy(semester.configuration)
        slots_before = self.slot_ids(semester)

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {'generation_config': config_with(weekends=['Funday'])},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.data['code'], 'invalid_calendar')
        self.assertEqual(response.data['errors'][0]['field'], 'weekends')
        semester.refresh_from_db()
        self.assertEqual(semester.configuration, config_before)
        self.assertEqual(self.slot_ids(semester), slots_before)

    def test_patch_added_holiday_with_lessons_without_confirm_conflicts(self):
        semester = self.synchronised_semester()
        plan = make_study_plan(semester, class_type=make_class_type(name='Семінар'))
        lesson = make_lesson(plan, time_slot=self.slots(semester).first())
        slots_before = self.slot_ids(semester)
        lessons_before = list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked'))

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {'generation_config': config_with(dates_excluded=[HOLIDAY.isoformat()])},
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.data['code'], 'schedule_exists')

        semester.refresh_from_db()
        self.assertNotIn('dates_excluded', semester.configuration)
        self.assertEqual(self.slot_ids(semester), slots_before)
        self.assertEqual(
            list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked')),
            lessons_before,
        )
        self.assertEqual(self.slots(semester).filter(date=HOLIDAY).count(), PERIODS)
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())

    def test_patch_changed_dates_included_with_lessons_conflicts(self):
        semester = self.synchronised_semester()
        plan = make_study_plan(semester, class_type=make_class_type(name='Семінар'))
        lesson = make_lesson(plan, time_slot=self.slots(semester).first())
        config_before = deepcopy(semester.configuration)
        slots_before = self.slot_ids(semester)
        lessons_before = list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked'))

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {'generation_config': config_with(dates_included=[SATURDAY.isoformat()])},
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.data['code'], 'schedule_exists')
        semester.refresh_from_db()
        self.assertEqual(semester.configuration, config_before)
        self.assertEqual(self.slot_ids(semester), slots_before)
        self.assertEqual(
            list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked')),
            lessons_before,
        )
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())

    def test_patch_changed_date_time_excluded_with_lessons_conflicts(self):
        semester = self.synchronised_semester()
        plan = make_study_plan(semester, class_type=make_class_type(name='Семінар'))
        lesson = make_lesson(plan, time_slot=self.slots(semester).first())
        config_before = deepcopy(semester.configuration)
        slots_before = self.slot_ids(semester)
        lessons_before = list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked'))

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {
                'generation_config': config_with(
                    date_time_excluded={THURSDAY_1.isoformat(): [1]}
                )
            },
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.data['code'], 'schedule_exists')
        semester.refresh_from_db()
        self.assertEqual(semester.configuration, config_before)
        self.assertEqual(self.slot_ids(semester), slots_before)
        self.assertEqual(
            list(Lesson.objects.values_list('id', 'time_slot_id', 'is_locked')),
            lessons_before,
        )
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())

    def test_patch_added_holiday_with_confirm_rebuilds_slots(self):
        semester = self.synchronised_semester()
        plan = make_study_plan(semester, class_type=make_class_type(name='Семінар'))
        make_lesson(plan, time_slot=self.slots(semester).first())

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {
                'generation_config': config_with(dates_excluded=[HOLIDAY.isoformat()]),
                'confirm_schedule_deletion': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data['deleted_lessons'], 1)
        self.assertFalse(
            Lesson.objects.filter(study_plan__semester=semester).exists()
        )
        self.assertFalse(self.slots(semester).filter(date=HOLIDAY).exists())
        self.assertEqual(self.slots(semester).count(), (9 - 1) * PERIODS)

    def test_patch_reordered_calendar_lists_keeps_lessons(self):
        config = config_with(
            dates_excluded=['2026-09-02', '2026-09-03'],
            day_time_excluded={'Monday': [3], 'Thursday': [2]},
        )
        semester = self.synchronised_semester(config=config)
        plan = make_study_plan(semester, class_type=make_class_type(name='Семінар'))
        slot = self.slots(semester).filter(is_available=True).first()
        lesson = make_lesson(plan, time_slot=slot)
        slots_before = self.slot_ids(semester)

        reordered = deepcopy(config)
        reordered['dates_excluded'].reverse()
        reordered['day_time_excluded'] = {
            'Thursday': [2],
            'Monday': [3],
        }
        response = self.client.patch(
            f'/api/semesters/{semester.pk}/',
            {'generation_config': reordered},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('deleted_lessons', response.data)
        self.assertEqual(self.slot_ids(semester), slots_before)
        lesson.refresh_from_db()
        self.assertEqual(lesson.time_slot_id, slot.pk)

    # --- validation errors -----------------------------------------------

    def test_invalid_calendar_families_return_400(self):
        cases = [
            ('malformed time row', config_with(time_schedule=['nope']), 'time_schedule[0]'),
            ('unknown weekday', config_with(weekends=['Funday']), 'weekends'),
            (
                'bad date format',
                config_with(dates_excluded=['02.09.2026']),
                'dates_excluded[0]',
            ),
            (
                'date outside semester',
                config_with(dates_included=['2027-01-01']),
                'dates_included[0]',
            ),
            (
                'date in both lists',
                config_with(
                    dates_excluded=['2026-09-02'],
                    dates_included=['2026-09-02'],
                ),
                'dates_included[0]',
            ),
            (
                'period out of range',
                config_with(day_time_excluded={'Thursday': [4]}),
                'day_time_excluded.Thursday',
            ),
            (
                'period zero',
                config_with(date_time_excluded={'2026-09-03': [0]}),
                'date_time_excluded.2026-09-03',
            ),
        ]
        for label, config, field in cases:
            with self.subTest(label):
                response = self.client.post(
                    CREATE_URL,
                    {
                        'name': f'Некоректний {label}',
                        'start_date': START.isoformat(),
                        'end_date': END.isoformat(),
                        'generation_config': config,
                    },
                    format='json',
                )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.data['code'], 'invalid_calendar')
                self.assertTrue(response.data['detail'])
                self.assertEqual(response.data['errors'][0]['field'], field)
                self.assertTrue(response.data['errors'][0]['detail'])

    def test_end_before_start_returns_400(self):
        response = self.client.post(
            CREATE_URL,
            {
                'name': 'Перевернутий',
                'start_date': END.isoformat(),
                'end_date': START.isoformat(),
                'generation_config': base_config(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.data['code'], 'invalid_calendar')
        self.assertEqual(response.data['errors'][0]['field'], 'end_date')

    def test_patch_name_only_skips_legacy_invalid_config(self):
        semester = make_semester(config={'time_schedule': 'nope'})

        response = self.client.patch(
            f'/api/semesters/{semester.pk}/', {'name': 'Перейменований'}, format='json'
        )

        self.assertEqual(response.status_code, 200, response.content)
        semester.refresh_from_db()
        self.assertEqual(semester.name, 'Перейменований')

    def test_sync_slots_with_invalid_stored_config_returns_400(self):
        semester = make_semester(config={'time_schedule': 'nope'})

        response = self.client.post(
            f'/api/semesters/{semester.pk}/sync_slots/', {}, format='json'
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.data['code'], 'invalid_calendar')
        self.assertEqual(response.data['errors'][0]['field'], 'time_schedule')
        self.assertFalse(self.slots(semester).exists())

    # --- generation -------------------------------------------------------

    def test_generation_never_uses_weekly_blocked_period(self):
        semester = self.synchronised_semester(
            config=config_with(day_time_excluded={'Thursday': [1]})
        )
        room_type = make_room_type('Лекційна')
        make_room(title='Л-30', capacity=30, room_type=room_type)
        group = make_group(amount=20)
        make_study_plan(
            semester,
            class_type=make_class_type(name='Лекція'),
            group=group,
            amount=6,
        )

        response = self.client.post(
            GENERATE_URL, {'semester_id': semester.pk}, format='json'
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIs(response.data['success'], True)
        self.assertGreaterEqual(response.data['created'], 1)
        placed = Lesson.objects.filter(
            study_plan__semester=semester, time_slot__isnull=False
        ).select_related('time_slot')
        self.assertTrue(placed.exists())
        for lesson in placed:
            slot = lesson.time_slot
            self.assertFalse(
                slot.date.isoweekday() == 4 and slot.period_number == 1, slot
            )
