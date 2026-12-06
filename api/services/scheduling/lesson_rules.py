"""Checked manual moves and per-slot reports for one lesson."""

from dataclasses import dataclass

from api.models import Room
from api.services.scheduling.django_adapter import (
    _slot_spec,
    build_occupancy_snapshot,
)
from api.services.scheduling.ledger import CONFLICT, OccupancyLedger, Violation
from api.services.scheduling.placement import _choose_room
from api.services.scheduling.snapshot import RoomSpec


@dataclass
class MoveResult:
    room: Room | None
    violations: list[Violation]


def check_move(
    *, study_plan, slot, current_room, requested_room, exclude_lesson_id
) -> MoveResult:
    """Check a lesson move and choose the room it may keep or take."""
    if slot is None:
        return MoveResult(None, [])
    if slot.semester_id != study_plan.semester_id:
        return MoveResult(
            current_room,
            [
                Violation(
                    "slot_other_semester",
                    CONFLICT,
                    "Пара належить іншому семестру",
                )
            ],
        )
    if not slot.is_available:
        return MoveResult(
            current_room,
            [
                Violation(
                    "slot_unavailable",
                    CONFLICT,
                    "Ця пара недоступна для планування",
                )
            ],
        )

    snapshot = build_occupancy_snapshot(study_plan.semester, exclude_lesson_id)
    ledger = OccupancyLedger(snapshot, daily_limit=0)
    ledger.book_locked()
    plan = next(item for item in snapshot.plans if item.id == study_plan.id)
    spec = _slot_spec(slot)
    violations = ledger.violations(
        plan, spec, ignore_daily_balance=True, chain_any=True
    )

    if requested_room is not None:
        violations += ledger.room_violations(plan, _room_spec(requested_room), spec)
        return MoveResult(requested_room, violations)

    if current_room is not None and not ledger.room_violations(
        plan, _room_spec(current_room), spec
    ):
        return MoveResult(current_room, violations)

    chosen = _choose_room(snapshot, ledger, plan, spec)
    if chosen is None:
        violations.append(
            Violation(
                "no_room",
                CONFLICT,
                "Немає вільної аудиторії потрібного типу й місткості",
            )
        )
        return MoveResult(None, violations)
    return MoveResult(Room.objects.get(pk=chosen.id), violations)


def slot_report(lesson) -> dict:
    """Report every available slot of the lesson's semester for the grid."""
    snapshot = build_occupancy_snapshot(lesson.study_plan.semester, lesson.id)
    ledger = OccupancyLedger(snapshot, daily_limit=0)
    ledger.book_locked()
    plan = next(item for item in snapshot.plans if item.id == lesson.study_plan_id)

    current_spec = _room_spec(lesson.room) if lesson.room is not None else None

    slots = []
    summary = {}
    for spec in snapshot.slots:
        violations = ledger.violations(
            plan, spec, ignore_daily_balance=True, chain_any=True
        )
        if current_spec is not None and not ledger.room_violations(
            plan, current_spec, spec
        ):
            room_id = current_spec.id
        else:
            chosen = _choose_room(snapshot, ledger, plan, spec)
            if chosen is None:
                violations.append(
                    Violation(
                        "no_room",
                        CONFLICT,
                        "Немає вільної аудиторії потрібного типу й місткості",
                    )
                )
                room_id = None
            else:
                room_id = chosen.id

        codes = list(dict.fromkeys(violation.code for violation in violations))
        for code in codes:
            summary[code] = summary.get(code, 0) + 1
        if any(violation.level == CONFLICT for violation in violations):
            status = "conflict"
        elif violations:
            status = "constraint"
        else:
            status = "ok"
        slots.append(
            {"slot": spec.id, "status": status, "room": room_id, "codes": codes}
        )

    return {
        "lesson": lesson.id,
        "locked": lesson.is_locked,
        "slots": slots,
        "summary": summary,
    }


def _room_spec(room) -> RoomSpec:
    return RoomSpec(room.id, room.room_type_id, room.capacity)
