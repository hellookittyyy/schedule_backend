"""Static feasibility report for a semester snapshot.

Pure, Django-free: the adapter builds the ``Snapshot`` and supplies display
names, this module only compares the demand of every teacher, group, plan and
room type with the slots the constraints leave available.
"""

from collections import defaultdict
from dataclasses import dataclass

BLOCK = "block"
WARN = "warn"

_CODE_RANK = {
    "teacher_overload": 0,
    "group_overload": 1,
    "no_room": 2,
    "room_type_overload": 3,
}
_SEVERITY_RANK = {BLOCK: 0, WARN: 1}


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str
    entity: dict
    detail: str
    numbers: dict

    def as_dict(self):
        return {
            "code": self.code,
            "severity": self.severity,
            "entity": self.entity,
            "detail": self.detail,
            "numbers": self.numbers,
        }


def check(snapshot, names=None):
    """Return the feasibility issues of ``snapshot``, most severe first."""
    demand = _plan_demand(snapshot)
    issues = []

    teacher_demand = defaultdict(int)
    group_demand = defaultdict(int)
    type_demand = defaultdict(int)
    for plan in snapshot.plans:
        required = demand[plan.id]
        teacher_demand[plan.teacher_id] += required
        for group_id in plan.group_ids:
            group_demand[group_id] += required
        if plan.room_type_id is not None:
            type_demand[plan.room_type_id] += required

    for teacher_id, required in teacher_demand.items():
        capacity = _capacity(snapshot, "teacher", teacher_id)
        if required > capacity:
            name = _name(names, "teacher", teacher_id)
            issues.append(
                Issue(
                    code="teacher_overload",
                    severity=BLOCK,
                    entity={"type": "teacher", "id": teacher_id, "name": name},
                    detail=(
                        f"Викладач {name}: {required} занять, "
                        f"а доступних слотів лише {capacity}"
                    ),
                    numbers={"demand": required, "capacity": capacity},
                )
            )

    for group_id, required in group_demand.items():
        capacity = _capacity(snapshot, "group", group_id)
        if required > capacity:
            name = _name(names, "group", group_id)
            issues.append(
                Issue(
                    code="group_overload",
                    severity=BLOCK,
                    entity={"type": "group", "id": group_id, "name": name},
                    detail=(
                        f"Група {name}: {required} занять, "
                        f"а доступних слотів лише {capacity}"
                    ),
                    numbers={"demand": required, "capacity": capacity},
                )
            )

    for plan in snapshot.plans:
        required = demand[plan.id]
        if required <= 0:
            continue
        typed_rooms = [
            room
            for room in snapshot.rooms
            if plan.room_type_id is None or room.type_id == plan.room_type_id
        ]
        if any(room.capacity >= plan.audience for room in typed_rooms):
            continue
        largest = max((room.capacity for room in typed_rooms), default=0)
        if largest == 0:
            detail = f"{plan.label}: немає жодної аудиторії потрібного типу"
        else:
            detail = (
                f"{plan.label}: немає аудиторії потрібного типу "
                f"на {plan.audience} місць (найбільша — {largest})"
            )
        issues.append(
            Issue(
                code="no_room",
                severity=BLOCK,
                entity={"type": "plan", "id": plan.id, "name": plan.label},
                detail=detail,
                numbers={"audience": plan.audience, "largest": largest},
            )
        )

    for type_id, required in type_demand.items():
        capacity = (
            sum(1 for room in snapshot.rooms if room.type_id == type_id)
            * len(snapshot.slots)
        )
        if required > capacity:
            name = _name(names, "room_type", type_id)
            issues.append(
                Issue(
                    code="room_type_overload",
                    severity=WARN,
                    entity={"type": "room_type", "id": type_id, "name": name},
                    detail=(
                        f"Аудиторії типу «{name}»: потрібно {required} занять, "
                        f"а місць у розкладі лише {capacity}"
                    ),
                    numbers={"demand": required, "capacity": capacity},
                )
            )

    issues.sort(
        key=lambda issue: (
            _SEVERITY_RANK[issue.severity],
            _CODE_RANK[issue.code],
            issue.entity["id"],
        )
    )
    return issues


def _plan_demand(snapshot):
    """Total lessons of every plan: what is left plus what is already booked."""
    demand = {plan.id: plan.remaining for plan in snapshot.plans}
    plan_ids = set(demand)
    for locked in snapshot.locked:
        if locked.plan_id in plan_ids:
            demand[locked.plan_id] += 1
    return demand


def _capacity(snapshot, scope, entity_id):
    """Usable slots of one entity after its own day-off, time-block and daily limits."""
    days_off = set()
    for day_off in snapshot.day_offs:
        if day_off.scope == scope and day_off.entity_id == entity_id:
            days_off.update(day_off.days)

    blocked = set()
    for time_block in snapshot.time_blocks:
        if time_block.scope == scope and time_block.entity_id == entity_id:
            for weekday, periods in time_block.blocks:
                for period in periods:
                    blocked.add((weekday, period))

    limits = [
        limit.limit
        for limit in snapshot.max_daily
        if limit.scope == scope and limit.entity_id == entity_id
    ]

    per_day = defaultdict(int)
    for slot in snapshot.slots:
        if slot.weekday in days_off or (slot.weekday, slot.period) in blocked:
            continue
        per_day[slot.date] += 1

    if limits:
        limit = min(limits)
        return sum(min(count, limit) for count in per_day.values())
    return sum(per_day.values())


def _name(names, kind, entity_id):
    if names is None:
        return f"№{entity_id}"
    return names.get((kind, entity_id), f"№{entity_id}")
