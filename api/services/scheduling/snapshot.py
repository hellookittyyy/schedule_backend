"""Plain-data snapshot of a semester handed to the placement core.

This module is deliberately Django-free: the adapter builds these values from
the ORM and the core consumes them.
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class PlanSpec:
    id: int
    teacher_id: int
    group_id: int | None
    stream_id: int | None
    group_ids: tuple[int, ...]
    audience: int
    room_type_id: int | None
    remaining: int
    is_exam: bool
    label: str


@dataclass(frozen=True)
class SlotSpec:
    id: int
    date: date
    period: int
    weekday: int


@dataclass(frozen=True)
class RoomSpec:
    id: int
    type_id: int
    capacity: int


@dataclass(frozen=True)
class DayOff:
    scope: str
    entity_id: int
    days: tuple[int, ...]


@dataclass(frozen=True)
class TimeBlock:
    scope: str
    entity_id: int
    blocks: tuple[tuple[int, tuple[int, ...]], ...]


@dataclass(frozen=True)
class MaxDaily:
    scope: str
    entity_id: int
    limit: int


@dataclass(frozen=True)
class Chain:
    leader_id: int
    follower_id: int
    gap: int


@dataclass(frozen=True)
class LockedPlacement:
    plan_id: int
    slot_id: int | None
    room_id: int | None


@dataclass(frozen=True)
class TeacherUnwanted:
    teacher_id: int
    weekday: int
    period: int


@dataclass(frozen=True)
class Snapshot:
    plans: tuple[PlanSpec, ...]
    slots: tuple[SlotSpec, ...]
    rooms: tuple[RoomSpec, ...]
    day_offs: tuple[DayOff, ...] = ()
    time_blocks: tuple[TimeBlock, ...] = ()
    max_daily: tuple[MaxDaily, ...] = ()
    chains: tuple[Chain, ...] = ()
    locked: tuple[LockedPlacement, ...] = ()
    locked_slots: tuple[SlotSpec, ...] = ()
    warnings: tuple[str, ...] = ()
    teacher_unwanted: tuple[TeacherUnwanted, ...] = ()
