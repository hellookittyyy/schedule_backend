"""Django adapter: load a semester into a snapshot and persist a placement result."""

from collections import defaultdict

from api.models import (
    Group,
    Lesson,
    Room,
    RoomType,
    SemesterConstraint,
    StudyPlan,
    Teacher,
    TimeSlot,
)
from api.services.scheduling.errors import InvalidConstraint, NoStudyPlans, NoTimeSlots
from api.services.scheduling.feasibility import check
from api.services.scheduling.snapshot import (
    Chain,
    DayOff,
    LockedPlacement,
    MaxDaily,
    PlanSpec,
    RoomSpec,
    SlotSpec,
    Snapshot,
    TeacherUnwanted,
    TimeBlock,
)

CONSTRAINT_TYPES = {
    "day_off",
    "time_block",
    "max_daily_lessons",
    "sequential_lessons",
    "unwanted_time",
}


def _locked_lessons(semester):
    return (
        Lesson.objects.filter(study_plan__semester=semester, is_locked=True)
        .select_related("time_slot")
        .order_by("study_plan_id", "time_slot__date", "time_slot__period_number", "id")
    )


def build_snapshot(semester) -> Snapshot:
    return _build(
        semester,
        occupied_lessons=_locked_lessons(semester),
        require_slots=True,
    )


def build_feasibility_snapshot(semester) -> Snapshot:
    return _build(
        semester,
        occupied_lessons=_locked_lessons(semester),
        require_slots=False,
    )


def feasibility_issues(semester, snapshot=None) -> list[dict]:
    if snapshot is None:
        try:
            snapshot = build_feasibility_snapshot(semester)
        except NoStudyPlans:
            return []

    teacher_ids = {plan.teacher_id for plan in snapshot.plans}
    group_ids = {group_id for plan in snapshot.plans for group_id in plan.group_ids}
    room_type_ids = {
        plan.room_type_id
        for plan in snapshot.plans
        if plan.room_type_id is not None
    }

    names = {}
    for teacher_id, name in Teacher.objects.filter(id__in=teacher_ids).values_list(
        "id", "name"
    ):
        names[("teacher", teacher_id)] = name
    for group_id, name in Group.objects.filter(id__in=group_ids).values_list(
        "id", "name"
    ):
        names[("group", group_id)] = name
    for type_id, name in RoomType.objects.filter(id__in=room_type_ids).values_list(
        "id", "name"
    ):
        names[("room_type", type_id)] = name

    return [issue.as_dict() for issue in check(snapshot, names)]


def build_occupancy_snapshot(semester, exclude_lesson_id=None) -> Snapshot:
    """Snapshot with every placed lesson of the semester booked as occupied."""
    lessons = Lesson.objects.filter(
        study_plan__semester=semester, time_slot__isnull=False
    ).select_related("time_slot")
    if exclude_lesson_id is not None:
        lessons = lessons.exclude(id=exclude_lesson_id)
    return _build(
        semester,
        occupied_lessons=lessons.order_by(
            "study_plan_id", "time_slot__date", "time_slot__period_number", "id"
        ),
        require_slots=False,
    )


def _build(semester, *, occupied_lessons, require_slots) -> Snapshot:
    plans = list(
        StudyPlan.objects.filter(semester=semester)
        .select_related(
            "group",
            "stream",
            "teacher",
            "subject",
            "class_type",
            "required_room_type",
        )
        .prefetch_related("stream__groups")
        .order_by("id")
    )
    if not plans:
        raise NoStudyPlans()

    occupied_lessons = list(occupied_lessons)
    slots = [
        _slot_spec(slot)
        for slot in TimeSlot.objects.filter(
            semester=semester, is_available=True
        ).order_by("date", "period_number")
    ]

    locked_counts = defaultdict(int)
    locked = []
    locked_slots = {}
    for lesson in occupied_lessons:
        locked_counts[lesson.study_plan_id] += 1
        locked.append(
            LockedPlacement(lesson.study_plan_id, lesson.time_slot_id, lesson.room_id)
        )
        slot = lesson.time_slot
        if slot is not None and not slot.is_available:
            locked_slots.setdefault(slot.id, _slot_spec(slot))

    plan_specs = [_plan_spec(plan, locked_counts[plan.id]) for plan in plans]

    if require_slots and not slots and any(plan.remaining > 0 for plan in plan_specs):
        raise NoTimeSlots()

    rooms = [
        RoomSpec(id=room.id, type_id=room.room_type_id, capacity=room.capacity)
        for room in Room.objects.all().order_by("capacity", "id")
    ]

    constraints = list(
        SemesterConstraint.objects.filter(semester=semester, is_active=True)
        .select_related("group", "teacher", "stream", "room")
        .order_by("id")
    )
    parsed = _parse_constraints(constraints, {plan.id for plan in plans})

    return Snapshot(
        plans=tuple(plan_specs),
        slots=tuple(slots),
        rooms=tuple(rooms),
        day_offs=parsed["day_offs"],
        time_blocks=parsed["time_blocks"],
        max_daily=parsed["max_daily"],
        chains=parsed["chains"],
        locked=tuple(locked),
        locked_slots=tuple(locked_slots.values()),
        warnings=tuple(parsed["warnings"]),
        teacher_unwanted=parsed["teacher_unwanted"],
    )


def write_result(semester, result) -> None:
    Lesson.objects.filter(
        study_plan__semester=semester, is_locked=False
    ).delete()

    lessons = [
        Lesson(
            study_plan_id=plan_id,
            time_slot_id=slot_id,
            room_id=room_id,
            is_locked=False,
        )
        for plan_id, slot_id, room_id in result.placed
    ]
    lessons.extend(
        Lesson(study_plan_id=plan_id, time_slot=None, room=None, is_locked=False)
        for plan_id in result.unassigned
    )
    Lesson.objects.bulk_create(lessons)


def _slot_spec(slot) -> SlotSpec:
    return SlotSpec(
        id=slot.id,
        date=slot.date,
        period=slot.period_number,
        weekday=slot.date.isoweekday(),
    )


def _plan_spec(plan, locked_count) -> PlanSpec:
    if plan.stream_id is not None:
        groups = list(plan.stream.groups.all())
        group_ids = tuple(sorted(group.id for group in groups))
        audience = sum(group.amount for group in groups)
    else:
        group_ids = (plan.group_id,) if plan.group_id is not None else ()
        audience = plan.group.amount if plan.group is not None else 0

    return PlanSpec(
        id=plan.id,
        teacher_id=plan.teacher_id,
        group_id=plan.group_id,
        stream_id=plan.stream_id,
        group_ids=group_ids,
        audience=audience,
        room_type_id=plan.required_room_type_id,
        remaining=max(0, plan.amount - locked_count),
        is_exam=plan.class_type.is_exam,
        label=str(plan),
    )


def parse_constraint(constraint, plan_ids):
    config = constraint.configuration
    if not isinstance(config, dict):
        _invalid(constraint, None, "невідомий тип")
    ctype = config.get("type")
    if ctype not in CONSTRAINT_TYPES:
        _invalid(constraint, ctype, "невідомий тип")

    if ctype == "day_off":
        scope, entity_id = _single_scope(constraint, ctype)
        if scope == "room":
            return ("warnings", _warn_room_scope(constraint, ctype))
        days = config.get("days")
        if not isinstance(days, list) or not all(
            _is_int(day) and 1 <= day <= 7 for day in days
        ):
            _invalid(
                constraint, ctype, 'поле "days" має бути списком днів тижня 1..7'
            )
        return ("day_offs", DayOff(scope, entity_id, tuple(days)))

    if ctype == "time_block":
        scope, entity_id = _single_scope(constraint, ctype)
        if scope == "room":
            return ("warnings", _warn_room_scope(constraint, ctype))
        blocks = ()
        if "value" in config:
            value = config["value"]
            if not isinstance(value, dict):
                _invalid(
                    constraint,
                    ctype,
                    'поле "value" має бути словником днів тижня',
                )
            blocks = tuple(
                _time_block_entries(constraint, ctype, value)
            )
        return ("time_blocks", TimeBlock(scope, entity_id, blocks))

    if ctype == "unwanted_time":
        scope, entity_id = _single_scope(constraint, ctype)
        if scope != "teacher":
            _invalid(
                constraint, ctype, "небажаний час задається лише для викладача"
            )
        value = config.get("value", {})
        if not isinstance(value, dict):
            _invalid(
                constraint,
                ctype,
                'поле "value" має бути словником днів тижня',
            )
        entries = _time_block_entries(constraint, ctype, value)
        return (
            "unwanted",
            tuple(
                TeacherUnwanted(entity_id, weekday, period)
                for weekday, periods in entries
                for period in periods
            ),
        )

    if ctype == "max_daily_lessons":
        scope, entity_id = _single_scope(constraint, ctype)
        limit = config.get("value", 4)
        if not _is_int(limit) or limit <= 0:
            _invalid(
                constraint,
                ctype,
                'поле "value" має бути додатним цілим числом',
            )
        return ("max_daily", MaxDaily(scope, entity_id, limit))

    value = config.get("value")
    if not isinstance(value, dict):
        _invalid(constraint, ctype, 'поле "value" має бути словником')
    leader_id = value.get("leader_plan_id")
    follower_id = value.get("follower_plan_id")
    if leader_id in (None, "") or follower_id in (None, ""):
        return ("warnings", _unfinished_chain_warning(constraint))
    if not _is_int(leader_id) or leader_id not in plan_ids:
        _invalid(
            constraint,
            ctype,
            "план лідера не знайдено в семестрі",
        )
    if not _is_int(follower_id) or follower_id not in plan_ids:
        _invalid(
            constraint,
            ctype,
            "план послідовника не знайдено в семестрі",
        )
    gap = value.get("time_gap")
    if not _is_int(gap) or gap < 0:
        _invalid(
            constraint,
            ctype,
            'поле "time_gap" має бути цілим числом >= 0',
        )
    return ("chains", Chain(leader_id, follower_id, gap))


def _parse_constraints(constraints, plan_ids):
    parsed = {
        "day_offs": [],
        "time_blocks": [],
        "max_daily": [],
        "chains": [],
        "warnings": [],
        "unwanted": [],
    }

    for constraint in constraints:
        bucket, item = parse_constraint(constraint, plan_ids)
        if bucket == "unwanted":
            parsed[bucket].extend(item)
        else:
            parsed[bucket].append(item)

    return {
        "day_offs": tuple(parsed["day_offs"]),
        "time_blocks": tuple(parsed["time_blocks"]),
        "max_daily": tuple(parsed["max_daily"]),
        "chains": tuple(parsed["chains"]),
        "warnings": tuple(parsed["warnings"]),
        "teacher_unwanted": tuple(
            sorted(
                set(parsed["unwanted"]),
                key=lambda item: (item.teacher_id, item.weekday, item.period),
            )
        ),
    }


def _time_block_entries(constraint, ctype, value):
    entries = []
    for weekday, periods in value.items():
        parsed_weekday = _parse_weekday(weekday)
        if parsed_weekday is None:
            _invalid(
                constraint,
                ctype,
                'поле "value" має містити дні тижня 1..7',
            )
        if not isinstance(periods, list) or not all(
            _is_int(period) and period > 0 for period in periods
        ):
            _invalid(
                constraint,
                ctype,
                'поле "value" має містити списки номерів пар',
            )
        entries.append((parsed_weekday, tuple(periods)))
    return entries


def _parse_weekday(key):
    if _is_int(key):
        weekday = key
    elif isinstance(key, str) and key.isdigit():
        weekday = int(key)
    else:
        return None
    if 1 <= weekday <= 7:
        return weekday
    return None


def _single_scope(constraint, ctype):
    entities = [
        (scope, entity_id)
        for scope, entity_id in (
            ("group", constraint.group_id),
            ("teacher", constraint.teacher_id),
            ("stream", constraint.stream_id),
            ("room", constraint.room_id),
        )
        if entity_id is not None
    ]
    if len(entities) != 1:
        _invalid(constraint, ctype, "потрібно вказати рівно одну сутність")
    return entities[0]


def _warn_room_scope(constraint, ctype):
    return (
        f"{_constraint_label(constraint)} ({ctype}, {_entity(constraint)}) "
        "пропущено: обмеження для аудиторії не підтримується"
    )


def _unfinished_chain_warning(constraint):
    if constraint.id is None:
        return "Ланцюжок пропущено: не обрано лідера або послідовника"
    return (
        f"Ланцюжок №{constraint.id} пропущено: "
        "не обрано лідера або послідовника"
    )


def _constraint_label(constraint):
    if constraint.id is None:
        return "Обмеження"
    return f"Обмеження №{constraint.id}"


def _invalid(constraint, ctype, reason):
    raise InvalidConstraint(
        f"{_constraint_label(constraint)} "
        f"({ctype or 'без типу'}, {_entity(constraint)}): {reason}"
    )


def _entity(constraint):
    return str(
        constraint.group
        or constraint.teacher
        or constraint.stream
        or constraint.room
        or "без сутності"
    )


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)
