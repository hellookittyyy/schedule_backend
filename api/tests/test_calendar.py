"""Unit tests for the pure semester calendar service (plan 0004 T1).

No database: every test passes plain dicts to the service.
"""

from datetime import date

from django.test import SimpleTestCase

from api.services.calendar import (
    FieldError,
    PlannedSlot,
    WEEKDAYS,
    plan_slots,
    slot_inputs,
    unwrap,
    validate_config,
)

START = date(2026, 9, 7)    # Monday
END = date(2026, 9, 13)     # Sunday

SCHEDULE = [["08:30", "09:50"], ["10:10", "11:30"]]


def make_config(**overrides):
    config = {
        "time_schedule": [list(row) for row in SCHEDULE],
        "weekends": ["Saturday", "Sunday"],
        "dates_excluded": ["2026-09-08"],
        "dates_included": ["2026-09-12"],
        "day_time_excluded": {"Thursday": [2]},
        "date_time_excluded": {"2026-09-09": [1]},
    }
    config.update(overrides)
    return config


def fields(errors):
    return [error.field for error in errors]


class FieldErrorTests(SimpleTestCase):
    def test_as_dict(self):
        error = FieldError("weekends", "деталь")
        self.assertEqual(error.as_dict(), {"field": "weekends", "detail": "деталь"})


class UnwrapTests(SimpleTestCase):
    def test_none(self):
        self.assertEqual(unwrap(None), {})

    def test_wrapped(self):
        inner = {"weekends": ["Sunday"]}
        self.assertEqual(unwrap({"generation_config": inner}), inner)

    def test_wrapped_none(self):
        self.assertEqual(unwrap({"generation_config": None}), {})

    def test_plain_dict(self):
        config = {"weekends": ["Sunday"]}
        self.assertIs(unwrap(config), config)

    def test_scalar_passthrough(self):
        self.assertEqual(unwrap(5), 5)


class ValidateConfigTests(SimpleTestCase):
    def test_valid_full_config(self):
        self.assertEqual(validate_config(make_config(), START, END), [])

    def test_nested_generation_config(self):
        wrapped = {"generation_config": make_config()}
        self.assertEqual(validate_config(wrapped, START, END), [])

    def test_nested_invalid(self):
        wrapped = {"generation_config": make_config(weekends=["Funday"])}
        self.assertEqual(fields(validate_config(wrapped, START, END)), ["weekends"])

    def test_empty_config_is_valid(self):
        self.assertEqual(validate_config({}, START, END), [])

    def test_empty_time_schedule_is_valid(self):
        self.assertEqual(validate_config({"time_schedule": []}, START, END), [])

    def test_none_values_are_empty(self):
        config = {
            "time_schedule": None,
            "weekends": None,
            "dates_excluded": None,
            "dates_included": None,
            "day_time_excluded": None,
            "date_time_excluded": None,
        }
        self.assertEqual(validate_config(config, START, END), [])

    def test_end_before_start(self):
        errors = validate_config({}, END, START)
        self.assertEqual(fields(errors), ["end_date"])
        self.assertEqual(errors[0].detail, "Дата завершення раніше за дату початку")

    def test_non_dict_config(self):
        errors = validate_config(["nope"], START, END)
        self.assertEqual(fields(errors), ["generation_config"])
        self.assertEqual(errors[0].detail, "Налаштування мають бути об'єктом")

    def test_non_dict_wrapper_stops(self):
        errors = validate_config({"generation_config": 5}, START, END)
        self.assertEqual(fields(errors), ["generation_config"])

    def test_non_dict_and_end_before_start(self):
        errors = validate_config(5, END, START)
        self.assertEqual(fields(errors), ["end_date", "generation_config"])

    def test_time_schedule_not_list(self):
        errors = validate_config(make_config(time_schedule="08:30"), START, END)
        self.assertEqual(fields(errors), ["time_schedule"])
        self.assertEqual(errors[0].detail, "Розклад дзвінків має бути списком")

    def test_time_schedule_bad_row(self):
        errors = validate_config(
            make_config(time_schedule=[["08:30"]], day_time_excluded={}), START, END
        )
        self.assertEqual(fields(errors), ["time_schedule[0]"])
        self.assertEqual(errors[0].detail, "Час має бути у форматі ГГ:ХХ")

    def test_time_schedule_bad_time(self):
        errors = validate_config(
            make_config(time_schedule=[["8.30", "9.50"]], day_time_excluded={}), START, END
        )
        self.assertEqual(fields(errors), ["time_schedule[0]"])
        self.assertEqual(errors[0].detail, "Час має бути у форматі ГГ:ХХ")

    def test_time_schedule_end_not_later(self):
        errors = validate_config(
            make_config(time_schedule=[["10:00", "10:00"]], day_time_excluded={}), START, END
        )
        self.assertEqual(fields(errors), ["time_schedule[0]"])
        self.assertEqual(errors[0].detail, "Кінець пари має бути пізніше за початок")

    def test_time_schedule_end_before_start(self):
        errors = validate_config(
            make_config(time_schedule=[["10:00", "09:00"]], day_time_excluded={}), START, END
        )
        self.assertEqual(fields(errors), ["time_schedule[0]"])

    def test_weekends_not_list(self):
        errors = validate_config(make_config(weekends="Sunday"), START, END)
        self.assertEqual(fields(errors), ["weekends"])
        self.assertEqual(errors[0].detail, "Вихідні мають бути списком")

    def test_weekend_unknown(self):
        errors = validate_config(make_config(weekends=["Funday"]), START, END)
        self.assertEqual(fields(errors), ["weekends"])
        self.assertEqual(errors[0].detail, "Невідомий день тижня: Funday")

    def test_dates_excluded_not_list(self):
        errors = validate_config(make_config(dates_excluded="2026-09-08"), START, END)
        self.assertEqual(fields(errors), ["dates_excluded"])
        self.assertEqual(errors[0].detail, "Має бути списком дат")

    def test_dates_included_not_list(self):
        errors = validate_config(make_config(dates_included={}), START, END)
        self.assertEqual(fields(errors), ["dates_included"])
        self.assertEqual(errors[0].detail, "Має бути списком дат")

    def test_date_bad_format(self):
        errors = validate_config(make_config(dates_excluded=["2026-9-8"]), START, END)
        self.assertEqual(fields(errors), ["dates_excluded[0]"])
        self.assertEqual(errors[0].detail, "Дата має бути у форматі РРРР-ММ-ДД")

    def test_date_outside_semester(self):
        errors = validate_config(make_config(dates_excluded=["2026-10-01"]), START, END)
        self.assertEqual(fields(errors), ["dates_excluded[0]"])
        self.assertEqual(errors[0].detail, "Дата поза межами семестру")

    def test_included_date_outside_semester(self):
        errors = validate_config(make_config(dates_included=["2026-10-01"]), START, END)
        self.assertEqual(fields(errors), ["dates_included[0]"])
        self.assertEqual(errors[0].detail, "Дата поза межами семестру")

    def test_date_in_both_lists(self):
        config = make_config(dates_excluded=["2026-09-12"])
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["dates_included[0]"])
        self.assertEqual(errors[0].detail, "Дата вже є серед виключених")

    def test_day_time_excluded_not_dict(self):
        errors = validate_config(make_config(day_time_excluded=[]), START, END)
        self.assertEqual(fields(errors), ["day_time_excluded"])
        self.assertEqual(errors[0].detail, "Має бути словником днів тижня")

    def test_day_time_excluded_unknown_day(self):
        config = make_config(day_time_excluded={"Funday": [1]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["day_time_excluded.Funday"])
        self.assertEqual(errors[0].detail, "Невідомий день тижня: Funday")

    def test_day_time_excluded_bad_period(self):
        config = make_config(day_time_excluded={"Monday": [0]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["day_time_excluded.Monday"])
        self.assertEqual(errors[0].detail, "Номери пар мають бути від 1 до 2")

    def test_day_time_excluded_bad_period_type(self):
        for value in (["1"], [True], [3]):
            with self.subTest(value=value):
                config = make_config(day_time_excluded={"Monday": value})
                errors = validate_config(config, START, END)
                self.assertEqual(fields(errors), ["day_time_excluded.Monday"])

    def test_day_time_periods_skipped_when_schedule_invalid(self):
        config = make_config(time_schedule="bad", day_time_excluded={"Monday": [99]})
        self.assertEqual(fields(validate_config(config, START, END)), ["time_schedule"])

    def test_period_errors_have_no_none_limit_when_schedule_invalid(self):
        config = make_config(time_schedule="bad", day_time_excluded={"Monday": "x"})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["time_schedule"])
        self.assertFalse(any("None" in error.detail for error in errors))

    def test_iso_week_date_rejected_in_excluded(self):
        errors = validate_config(make_config(dates_excluded=["2026-W36-2"]), START, END)
        self.assertEqual(fields(errors), ["dates_excluded[0]"])
        self.assertEqual(errors[0].detail, "Дата має бути у форматі РРРР-ММ-ДД")

    def test_iso_week_date_rejected_in_date_time_excluded(self):
        config = make_config(date_time_excluded={"2026-W36-2": [1]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["date_time_excluded.2026-W36-2"])
        self.assertEqual(errors[0].detail, "Дата має бути у форматі РРРР-ММ-ДД")

    def test_date_time_excluded_not_dict(self):
        errors = validate_config(make_config(date_time_excluded=[]), START, END)
        self.assertEqual(fields(errors), ["date_time_excluded"])
        self.assertEqual(errors[0].detail, "Має бути словником дат")

    def test_date_time_excluded_bad_date(self):
        config = make_config(date_time_excluded={"2026-9-9": [1]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["date_time_excluded.2026-9-9"])
        self.assertEqual(errors[0].detail, "Дата має бути у форматі РРРР-ММ-ДД")

    def test_date_time_excluded_date_outside(self):
        config = make_config(date_time_excluded={"2026-10-01": [1]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["date_time_excluded.2026-10-01"])
        self.assertEqual(errors[0].detail, "Дата поза межами семестру")

    def test_date_time_excluded_bad_period(self):
        config = make_config(date_time_excluded={"2026-09-09": [5]})
        errors = validate_config(config, START, END)
        self.assertEqual(fields(errors), ["date_time_excluded.2026-09-09"])
        self.assertEqual(errors[0].detail, "Номери пар мають бути від 1 до 2")

    def test_weekdays_constant(self):
        self.assertEqual(WEEKDAYS["Monday"], 1)
        self.assertEqual(WEEKDAYS["Sunday"], 7)


class PlanSlotsTests(SimpleTestCase):
    def test_weekend_skipped(self):
        slots = plan_slots({"time_schedule": SCHEDULE, "weekends": ["Saturday", "Sunday"]}, START, END)
        self.assertFalse(any(p.date in (date(2026, 9, 12), date(2026, 9, 13)) for p in slots))
        self.assertEqual(len(slots), 10)

    def test_holiday_skipped(self):
        config = {
            "time_schedule": SCHEDULE,
            "weekends": ["Saturday", "Sunday"],
            "dates_excluded": ["2026-09-08"],
        }
        slots = plan_slots(config, START, END)
        self.assertFalse(any(p.date == date(2026, 9, 8) for p in slots))
        self.assertEqual(len(slots), 8)

    def test_extra_working_day_on_weekend(self):
        config = {
            "time_schedule": SCHEDULE,
            "weekends": ["Saturday", "Sunday"],
            "dates_included": ["2026-09-12"],
        }
        slots = plan_slots(config, START, END)
        saturday = [p for p in slots if p.date == date(2026, 9, 12)]
        self.assertEqual(len(saturday), 2)

    def test_extra_working_day_uses_real_weekday(self):
        config = {
            "time_schedule": SCHEDULE,
            "weekends": ["Saturday", "Sunday"],
            "dates_included": ["2026-09-12"],
            "day_time_excluded": {"Saturday": [2]},
        }
        slots = plan_slots(config, START, END)
        saturday = {p.period: p.is_available for p in slots if p.date == date(2026, 9, 12)}
        self.assertEqual(saturday, {1: True, 2: False})

    def test_weekly_blocked_period(self):
        config = {
            "time_schedule": SCHEDULE,
            "weekends": ["Saturday", "Sunday"],
            "day_time_excluded": {"Thursday": [2]},
        }
        slots = plan_slots(config, START, END)
        for planned in slots:
            expected = not (planned.date.isoweekday() == 4 and planned.period == 2)
            self.assertEqual(planned.is_available, expected, planned)

    def test_dated_blocked_period(self):
        config = {
            "time_schedule": SCHEDULE,
            "weekends": ["Saturday", "Sunday"],
            "date_time_excluded": {"2026-09-09": [1]},
        }
        slots = plan_slots(config, START, END)
        for planned in slots:
            expected = not (planned.date == date(2026, 9, 9) and planned.period == 1)
            self.assertEqual(planned.is_available, expected, planned)

    def test_slot_shape(self):
        config = {"time_schedule": [["08:30", "09:50"]]}
        slots = plan_slots(config, START, START)
        self.assertEqual(
            slots,
            [PlannedSlot(date=START, period=1, start="08:30", end="09:50", is_available=True)],
        )

    def test_nested_generation_config(self):
        config = {"generation_config": {"time_schedule": SCHEDULE, "weekends": ["Sunday"]}}
        slots = plan_slots(config, START, END)
        self.assertEqual(len(slots), 12)

    def test_empty_time_schedule(self):
        self.assertEqual(plan_slots({"time_schedule": []}, START, END), [])

    def test_periods_are_one_based(self):
        config = {"time_schedule": SCHEDULE}
        slots = plan_slots(config, START, START)
        self.assertEqual([p.period for p in slots], [1, 2])


class SlotInputsTests(SimpleTestCase):
    def test_valid_config_is_hashable(self):
        inputs = slot_inputs(make_config())
        hash(inputs)

    def test_reordered_lists_compare_equal(self):
        first = make_config(
            time_schedule=[["08:30", "09:50"], ["10:10", "11:30"]],
            weekends=["Saturday", "Sunday"],
            dates_excluded=["2026-09-08", "2026-09-10"],
            dates_included=["2026-09-12", "2026-09-13"],
            day_time_excluded={"Thursday": [2, 1]},
            date_time_excluded={"2026-09-09": [1]},
        )
        second = make_config(
            time_schedule=[["08:30", "09:50"], ["10:10", "11:30"]],
            weekends=["Sunday", "Saturday"],
            dates_excluded=["2026-09-10", "2026-09-08"],
            dates_included=["2026-09-13", "2026-09-12"],
            day_time_excluded={"Thursday": [1, 2]},
            date_time_excluded={"2026-09-09": [1]},
        )
        self.assertEqual(slot_inputs(first), slot_inputs(second))

    def test_reordered_dict_keys_compare_equal(self):
        first = make_config(
            day_time_excluded={"Monday": [1], "Thursday": [2]},
            date_time_excluded={"2026-09-09": [1], "2026-09-10": [2]},
        )
        second = make_config(
            day_time_excluded={"Thursday": [2], "Monday": [1]},
            date_time_excluded={"2026-09-10": [2], "2026-09-09": [1]},
        )
        self.assertEqual(slot_inputs(first), slot_inputs(second))

    def test_changed_value_differs(self):
        self.assertNotEqual(
            slot_inputs(make_config()),
            slot_inputs(make_config(day_time_excluded={"Thursday": [1]})),
        )
        self.assertNotEqual(
            slot_inputs(make_config()),
            slot_inputs(make_config(dates_excluded=["2026-09-09"])),
        )
        self.assertNotEqual(
            slot_inputs(make_config()),
            slot_inputs(make_config(time_schedule=[["09:00", "10:20"]])),
        )
        self.assertNotEqual(
            slot_inputs(make_config()),
            slot_inputs(make_config(dates_included=["2026-09-13"])),
        )
        self.assertNotEqual(
            slot_inputs(make_config()),
            slot_inputs(make_config(date_time_excluded={"2026-09-10": [1]})),
        )

    def test_does_not_raise_on_malformed_config(self):
        self.assertEqual(len(slot_inputs({"weekends": 5, "dates_excluded": [[1]]})), 6)

    def test_malformed_parts_become_empty(self):
        self.assertEqual(slot_inputs({"time_schedule": 5, "weekends": None}), ((),) * 6)

    def test_none_config(self):
        self.assertEqual(slot_inputs(None), ((),) * 6)

    def test_nested_wrapper(self):
        self.assertEqual(
            slot_inputs({"generation_config": make_config()}),
            slot_inputs(make_config()),
        )

    def test_unhashable_items_normalised(self):
        inputs = slot_inputs({"weekends": [["Monday"]], "dates_included": [{"a": 1}]})
        hash(inputs)
