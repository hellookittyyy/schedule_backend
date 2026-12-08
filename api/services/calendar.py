"""Pure semester calendar rules (plan 0004 phase 1).

No Django imports and no database access: the module validates the stored
``Semester.configuration`` and expands it into time slots. The ORM adapter
(``Semester.synchronize_slots``) and the serializers call into it.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

WEEKDAYS = {
    "Monday": 1,
    "Tuesday": 2,
    "Wednesday": 3,
    "Thursday": 4,
    "Friday": 5,
    "Saturday": 6,
    "Sunday": 7,
}

_TIME_FORMAT = "%H:%M"


@dataclass(frozen=True)
class FieldError:
    field: str
    detail: str

    def as_dict(self) -> dict:
        return {"field": self.field, "detail": self.detail}


@dataclass(frozen=True)
class PlannedSlot:
    date: date
    period: int
    start: str
    end: str
    is_available: bool


def unwrap(config) -> dict:
    """Return the calendar config, accepting the ``{"generation_config": ...}`` wrapper."""
    if config is None:
        return {}
    if isinstance(config, dict) and "generation_config" in config:
        return config["generation_config"] or {}
    return config


def _parse_date(value):
    """Parse a ``YYYY-MM-DD`` string, returning ``None`` when it is malformed."""
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    if parsed.isoformat() != value:
        return None
    return parsed


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, _TIME_FORMAT).time()
    except ValueError:
        return None


def _schedule_rows(time_schedule):
    """Yield ``(index, row)`` pairs when ``time_schedule`` is a list."""
    if not isinstance(time_schedule, list):
        return
    for index, row in enumerate(time_schedule):
        yield index, row


def _row_is_valid(row):
    if not isinstance(row, (list, tuple)) or len(row) != 2:
        return False
    return all(_parse_time(part) is not None for part in row)


def validate_config(config, start, end) -> list:
    """Validate a calendar config against the semester range.

    Returns one :class:`FieldError` per problem, in the documented order.
    """
    errors = []

    if end < start:
        errors.append(FieldError("end_date", "Дата завершення раніше за дату початку"))

    cfg = unwrap(config)
    if not isinstance(cfg, dict):
        errors.append(FieldError("generation_config", "Налаштування мають бути об'єктом"))
        return errors

    time_schedule = cfg.get("time_schedule")
    schedule_ok = time_schedule is None or isinstance(time_schedule, list)
    if not schedule_ok:
        errors.append(FieldError("time_schedule", "Розклад дзвінків має бути списком"))
    else:
        for index, row in _schedule_rows(time_schedule):
            if not _row_is_valid(row):
                errors.append(FieldError(f"time_schedule[{index}]", "Час має бути у форматі ГГ:ХХ"))
                continue
            if _parse_time(row[1]) <= _parse_time(row[0]):
                errors.append(
                    FieldError(
                        f"time_schedule[{index}]",
                        "Кінець пари має бути пізніше за початок",
                    )
                )

    weekends = cfg.get("weekends")
    if weekends is not None:
        if not isinstance(weekends, list):
            errors.append(FieldError("weekends", "Вихідні мають бути списком"))
        else:
            for item in weekends:
                if item not in WEEKDAYS:
                    errors.append(FieldError("weekends", f"Невідомий день тижня: {item}"))

    dates_excluded = cfg.get("dates_excluded")
    excluded_dates = set()
    if dates_excluded is not None:
        if not isinstance(dates_excluded, list):
            errors.append(FieldError("dates_excluded", "Має бути списком дат"))
        else:
            for index, item in enumerate(dates_excluded):
                parsed = _parse_date(item)
                if parsed is None:
                    errors.append(
                        FieldError(f"dates_excluded[{index}]", "Дата має бути у форматі РРРР-ММ-ДД")
                    )
                    continue
                excluded_dates.add(parsed)
                if not start <= parsed <= end:
                    errors.append(FieldError(f"dates_excluded[{index}]", "Дата поза межами семестру"))

    dates_included = cfg.get("dates_included")
    if dates_included is not None:
        if not isinstance(dates_included, list):
            errors.append(FieldError("dates_included", "Має бути списком дат"))
        else:
            for index, item in enumerate(dates_included):
                parsed = _parse_date(item)
                if parsed is None:
                    errors.append(
                        FieldError(f"dates_included[{index}]", "Дата має бути у форматі РРРР-ММ-ДД")
                    )
                    continue
                if not start <= parsed <= end:
                    errors.append(FieldError(f"dates_included[{index}]", "Дата поза межами семестру"))
                if parsed in excluded_dates:
                    errors.append(FieldError(f"dates_included[{index}]", "Дата вже є серед виключених"))

    period_limit = len(time_schedule or []) if schedule_ok else None

    def _check_periods(field, value):
        if period_limit is None:
            return True
        if not isinstance(value, list):
            return False
        for period in value:
            if isinstance(period, bool) or not isinstance(period, int):
                return False
            if not 1 <= period <= period_limit:
                return False
        return True

    day_time_excluded = cfg.get("day_time_excluded")
    if day_time_excluded is not None:
        if not isinstance(day_time_excluded, dict):
            errors.append(FieldError("day_time_excluded", "Має бути словником днів тижня"))
        else:
            for key, value in day_time_excluded.items():
                field = f"day_time_excluded.{key}"
                if key not in WEEKDAYS:
                    errors.append(FieldError(field, f"Невідомий день тижня: {key}"))
                    continue
                if not _check_periods(field, value):
                    errors.append(
                        FieldError(field, f"Номери пар мають бути від 1 до {period_limit}")
                    )

    date_time_excluded = cfg.get("date_time_excluded")
    if date_time_excluded is not None:
        if not isinstance(date_time_excluded, dict):
            errors.append(FieldError("date_time_excluded", "Має бути словником дат"))
        else:
            for key, value in date_time_excluded.items():
                field = f"date_time_excluded.{key}"
                parsed = _parse_date(key)
                if parsed is None:
                    errors.append(FieldError(field, "Дата має бути у форматі РРРР-ММ-ДД"))
                    continue
                if not start <= parsed <= end:
                    errors.append(FieldError(field, "Дата поза межами семестру"))
                if not _check_periods(field, value):
                    errors.append(
                        FieldError(field, f"Номери пар мають бути від 1 до {period_limit}")
                    )

    return errors


def _date_set(values):
    if not isinstance(values, list):
        return set()
    parsed = set()
    for value in values:
        day = _parse_date(value)
        if day is not None:
            parsed.add(day)
    return parsed


def plan_slots(config, start, end) -> list:
    """Expand a valid config into the semester's planned slots."""
    cfg = unwrap(config)
    if not isinstance(cfg, dict):
        cfg = {}

    time_schedule = cfg.get("time_schedule") or []
    weekends = set(cfg.get("weekends") or [])
    dates_excluded = _date_set(cfg.get("dates_excluded"))
    dates_included = _date_set(cfg.get("dates_included"))
    day_time_excluded = cfg.get("day_time_excluded") or {}
    date_time_excluded = cfg.get("date_time_excluded") or {}

    weekday_names = {number: name for name, number in WEEKDAYS.items()}
    slots = []
    current = start
    while current <= end:
        weekday_name = weekday_names[current.isoweekday()]
        is_working = (
            weekday_name not in weekends or current in dates_included
        ) and current not in dates_excluded
        if is_working:
            weekday_blocked = day_time_excluded.get(weekday_name, [])
            date_blocked = date_time_excluded.get(current.isoformat(), [])
            for index, row in enumerate(time_schedule):
                period = index + 1
                slots.append(
                    PlannedSlot(
                        date=current,
                        period=period,
                        start=row[0],
                        end=row[1],
                        is_available=not (period in weekday_blocked or period in date_blocked),
                    )
                )
        current += timedelta(days=1)
    return slots


def _safe_hashable(value):
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


def _safe_sorted(values):
    return tuple(sorted(values, key=lambda item: (type(item).__name__, repr(item))))


def _tuple_part(values):
    if not isinstance(values, list):
        return ()
    return _safe_sorted(_safe_hashable(item) for item in values)


def _rows_part(rows):
    if not isinstance(rows, list):
        return ()
    result = []
    for row in rows:
        if isinstance(row, (list, tuple)):
            result.append(tuple(_safe_hashable(item) for item in row))
        else:
            result.append(_safe_hashable(row))
    return tuple(result)


def _mapping_part(mapping):
    if not isinstance(mapping, dict):
        return ()
    items = []
    for key, value in mapping.items():
        if isinstance(value, list):
            normalised = _tuple_part(value)
        else:
            normalised = ()
        items.append((_safe_hashable(key), normalised))
    return _safe_sorted(items)


def slot_inputs(config) -> tuple:
    """Normalised, hashable slot inputs for the re-sync comparison."""
    cfg = unwrap(config)
    if not isinstance(cfg, dict):
        cfg = {}

    return (
        _rows_part(cfg.get("time_schedule")),
        _tuple_part(cfg.get("weekends")),
        _tuple_part(cfg.get("dates_excluded")),
        _tuple_part(cfg.get("dates_included")),
        _mapping_part(cfg.get("day_time_excluded")),
        _mapping_part(cfg.get("date_time_excluded")),
    )
