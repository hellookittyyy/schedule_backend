"""Soft-constraint penalty of a set of booked lessons.

Deliberately Django-free: the optimiser feeds this module plain snapshots.
"""

import math
from collections import Counter
from dataclasses import dataclass

WEIGHT_FIELDS = ("group_gaps", "teacher_gaps", "day_load", "late", "unwanted")


@dataclass(frozen=True)
class PenaltyWeights:
    group_gaps: float = 3.0
    teacher_gaps: float = 2.0
    day_load: float = 1.0
    late: float = 1.0
    unwanted: float = 5.0
    late_from: int = 5

    @classmethod
    def from_config(cls, value) -> "PenaltyWeights":
        if not isinstance(value, dict):
            return cls()
        kwargs = {}
        for name in WEIGHT_FIELDS:
            if name not in value:
                continue
            raw = value[name]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                continue
            try:
                number = float(raw)
            except OverflowError:
                continue
            if not math.isfinite(number) or number < 0:
                continue
            kwargs[name] = number
        if "late_from" in value:
            raw = value["late_from"]
            if not isinstance(raw, bool) and isinstance(raw, int) and raw >= 1:
                kwargs["late_from"] = raw
        return cls(**kwargs)


@dataclass(frozen=True)
class Breakdown:
    group_gaps: int
    teacher_gaps: int
    day_load: int
    late: int
    unwanted: int
    total: float

    def as_dict(self) -> dict:
        return {
            "group_gaps": self.group_gaps,
            "teacher_gaps": self.teacher_gaps,
            "day_load": self.day_load,
            "late": self.late,
            "unwanted": self.unwanted,
            "total": self.total,
        }


def _gap(counter) -> int:
    if not counter:
        return 0
    periods = counter.keys()
    return max(periods) - min(periods) + 1 - len(periods)


def _load(counter) -> int:
    return sum(counter.values()) ** 2


class PenaltyState:
    def __init__(self, snapshot, weights: PenaltyWeights):
        self.snapshot = snapshot
        self.weights = weights
        self._group_periods = {}
        self._teacher_periods = {}
        self._added = Counter()
        self._group_gaps = 0
        self._teacher_gaps = 0
        self._day_load = 0
        self._late = 0
        self._unwanted = 0
        self._unwanted_slots = {
            (item.teacher_id, item.weekday, item.period)
            for item in snapshot.teacher_unwanted
        }

    def add(self, plan, slot) -> None:
        self._added[(plan.id, slot.id)] += 1
        self._shift_groups(plan, slot, 1)
        self._shift_teacher(plan, slot, 1)
        if slot.period >= self.weights.late_from:
            self._late += 1
        if (plan.teacher_id, slot.weekday, slot.period) in self._unwanted_slots:
            self._unwanted += 1

    def remove(self, plan, slot) -> None:
        key = (plan.id, slot.id)
        if not self._added[key]:
            raise ValueError(f"lesson ({plan.id}, {slot.id}) is not added")
        self._added[key] -= 1
        if not self._added[key]:
            del self._added[key]
        self._shift_groups(plan, slot, -1)
        self._shift_teacher(plan, slot, -1)
        if slot.period >= self.weights.late_from:
            self._late -= 1
        if (plan.teacher_id, slot.weekday, slot.period) in self._unwanted_slots:
            self._unwanted -= 1

    @property
    def total(self) -> float:
        weights = self.weights
        return (
            self._group_gaps * weights.group_gaps
            + self._teacher_gaps * weights.teacher_gaps
            + self._day_load * weights.day_load
            + self._late * weights.late
            + self._unwanted * weights.unwanted
        )

    def breakdown(self) -> Breakdown:
        return Breakdown(
            group_gaps=self._group_gaps,
            teacher_gaps=self._teacher_gaps,
            day_load=self._day_load,
            late=self._late,
            unwanted=self._unwanted,
            total=self.total,
        )

    def _shift_groups(self, plan, slot, sign) -> None:
        for group_id in plan.group_ids:
            key = (group_id, slot.date)
            counter = self._group_periods.get(key)
            if counter is None:
                counter = Counter()
                self._group_periods[key] = counter
            self._group_gaps -= _gap(counter)
            self._day_load -= _load(counter)
            counter[slot.period] += sign
            if counter[slot.period] <= 0:
                del counter[slot.period]
            if not counter:
                del self._group_periods[key]
            self._group_gaps += _gap(counter)
            self._day_load += _load(counter)

    def _shift_teacher(self, plan, slot, sign) -> None:
        key = (plan.teacher_id, slot.date)
        counter = self._teacher_periods.get(key)
        if counter is None:
            counter = Counter()
            self._teacher_periods[key] = counter
        self._teacher_gaps -= _gap(counter)
        counter[slot.period] += sign
        if counter[slot.period] <= 0:
            del counter[slot.period]
        if not counter:
            del self._teacher_periods[key]
        self._teacher_gaps += _gap(counter)


def evaluate(snapshot, placements, weights) -> Breakdown:
    plans = {plan.id: plan for plan in snapshot.plans}
    slots = {slot.id: slot for slot in snapshot.slots}
    slots.update({slot.id: slot for slot in snapshot.locked_slots})
    state = PenaltyState(snapshot, weights)
    for locked in snapshot.locked:
        if locked.slot_id is None:
            continue
        plan = plans.get(locked.plan_id)
        slot = slots.get(locked.slot_id)
        if plan is None or slot is None:
            continue
        state.add(plan, slot)
    for plan_id, slot_id in placements:
        plan = plans.get(plan_id)
        slot = slots.get(slot_id)
        if plan is None or slot is None:
            continue
        state.add(plan, slot)
    return state.breakdown()
