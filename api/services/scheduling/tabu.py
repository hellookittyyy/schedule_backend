"""Tabu search over the greedy placement start.

Deliberately Django-free: the optimiser works on plain snapshots.
"""

import random
import time
from dataclasses import dataclass, field

from api.services.scheduling.ledger import OccupancyLedger
from api.services.scheduling.penalty import (
    Breakdown,
    PenaltyState,
    PenaltyWeights,
    evaluate,
)
from api.services.scheduling.placement import choose_room
from api.services.scheduling.snapshot import SlotSpec


@dataclass(frozen=True)
class TabuSettings:
    seed: int = 1
    time_budget: float = 10.0
    max_iterations: int = 5000
    max_stale: int = 500
    tenure: int = 20
    sample_size: int = 50
    weights: PenaltyWeights = field(default_factory=PenaltyWeights)


@dataclass
class OptimiseResult:
    placed: list[tuple[int, int, int]]
    unassigned: list[int]
    logs: list[str]
    start: Breakdown
    best: Breakdown
    iterations: int
    history: list[float]
    stopped_by: str


@dataclass
class _Lesson:
    plan: object
    slot: SlotSpec | None = None
    room: object | None = None


@dataclass
class _Outcome:
    key: tuple[int, float]
    arrivals: list[tuple[int, int]]
    departures: list[tuple[int, int]]
    changes: list[tuple[int, object, object]]


class _Search:
    def __init__(self, snapshot, start, settings: TabuSettings):
        self.snapshot = snapshot
        self.settings = settings
        self.plans = {plan.id: plan for plan in snapshot.plans}
        self.slots = {slot.id: slot for slot in snapshot.slots}
        self.locked_slots = {slot.id: slot for slot in snapshot.locked_slots}
        self.rooms = {room.id: room for room in snapshot.rooms}
        self.fixed = {chain.leader_id for chain in snapshot.chains}
        self.fixed.update(chain.follower_id for chain in snapshot.chains)

        self.ledger = OccupancyLedger(snapshot, daily_limit=10**9)
        self.ledger.book_locked()
        self.penalty = PenaltyState(snapshot, settings.weights)
        for locked in snapshot.locked:
            if locked.slot_id is None:
                continue
            plan = self.plans.get(locked.plan_id)
            slot = self.slot(locked.slot_id)
            if plan is None or slot is None:
                continue
            self.penalty.add(plan, slot)

        self.lessons = [
            _Lesson(self.plans[plan_id]) for plan_id, _, _ in start.placed
        ]
        self.lessons.extend(
            _Lesson(self.plans[plan_id]) for plan_id in start.unassigned
        )
        self._unplaced = len(self.lessons)
        self.by_slot: dict[int, set[int]] = {}
        for index, (_, slot_id, room_id) in enumerate(start.placed):
            slot = self.slot(slot_id)
            room = self.rooms.get(room_id) if room_id is not None else None
            self._place(index, slot, room)

    def slot(self, slot_id: int) -> SlotSpec | None:
        slot = self.slots.get(slot_id)
        if slot is None:
            slot = self.locked_slots.get(slot_id)
        return slot

    def movable(self, index: int) -> bool:
        return self.lessons[index].plan.id not in self.fixed

    def key(self) -> tuple[int, float]:
        return (self._unplaced, round(self.penalty.total, 6))

    def placed_lessons(self) -> list[tuple[int, int, int] | None]:
        return [
            (lesson.plan.id, lesson.slot.id, lesson.room.id if lesson.room else None)
            if lesson.slot is not None
            else None
            for lesson in self.lessons
        ]

    def _place(self, index: int, slot: SlotSpec, room) -> None:
        lesson = self.lessons[index]
        self.ledger.book(lesson.plan, slot, room)
        self.penalty.add(lesson.plan, slot)
        self.by_slot.setdefault(slot.id, set()).add(index)
        lesson.slot = slot
        lesson.room = room
        self._unplaced -= 1

    def _take_out(self, index: int) -> None:
        lesson = self.lessons[index]
        slot = lesson.slot
        self.ledger.unbook(lesson.plan, slot, lesson.room)
        self.penalty.remove(lesson.plan, slot)
        indices = self.by_slot[slot.id]
        indices.discard(index)
        if not indices:
            del self.by_slot[slot.id]
        lesson.slot = None
        lesson.room = None
        self._unplaced += 1

    def _room_for(self, plan, slot: SlotSpec):
        if not self.ledger.fits(plan, slot, ignore_daily_balance=True):
            return None
        return choose_room(self.snapshot, self.ledger, plan, slot)

    def undo(self, changes: list[tuple[int, object, object]]) -> None:
        for index, _, _ in reversed(changes):
            if self.lessons[index].slot is not None:
                self._take_out(index)
        for index, old_slot, old_room in changes:
            if old_slot is not None:
                self._place(index, old_slot, old_room)

    def try_move(self, desc: tuple) -> _Outcome | None:
        kind = desc[0]
        if kind == "relocate":
            return self._relocate(desc[1], desc[2])
        if kind == "swap":
            return self._swap(desc[1], desc[2])
        return self._place_lesson(desc[1], desc[2])

    def _relocate(self, index: int, slot: SlotSpec) -> _Outcome | None:
        lesson = self.lessons[index]
        if not self.movable(index) or lesson.slot is None:
            return None
        if lesson.slot.id == slot.id:
            return None
        old_slot, old_room = lesson.slot, lesson.room
        changes = [(index, old_slot, old_room)]
        self._take_out(index)
        room = self._room_for(lesson.plan, slot)
        if room is None:
            self.undo(changes)
            return None
        self._place(index, slot, room)
        return _Outcome(
            self.key(),
            [(lesson.plan.id, slot.id)],
            [(lesson.plan.id, old_slot.id)],
            changes,
        )

    def _swap(self, i: int, j: int) -> _Outcome | None:
        first, second = self.lessons[i], self.lessons[j]
        if not self.movable(i) or not self.movable(j):
            return None
        if first.slot is None or second.slot is None:
            return None
        if first.plan.id == second.plan.id or first.slot.id == second.slot.id:
            return None
        slot_i, room_i = first.slot, first.room
        slot_j, room_j = second.slot, second.room
        changes = [(i, slot_i, room_i), (j, slot_j, room_j)]
        self._take_out(i)
        self._take_out(j)
        room = self._room_for(first.plan, slot_j)
        if room is None:
            self.undo(changes)
            return None
        self._place(i, slot_j, room)
        room = self._room_for(second.plan, slot_i)
        if room is None:
            self.undo(changes)
            return None
        self._place(j, slot_i, room)
        return _Outcome(
            self.key(),
            [(first.plan.id, slot_j.id), (second.plan.id, slot_i.id)],
            [(first.plan.id, slot_i.id), (second.plan.id, slot_j.id)],
            changes,
        )

    def _place_lesson(self, index: int, slot: SlotSpec) -> _Outcome | None:
        lesson = self.lessons[index]
        if not self.movable(index) or lesson.slot is not None:
            return None
        room = self._room_for(lesson.plan, slot)
        if room is not None:
            self._place(index, slot, room)
            return _Outcome(
                self.key(), [(lesson.plan.id, slot.id)], [], [(index, None, None)]
            )
        changes = [(index, None, None)]
        for occupant_index in sorted(self.by_slot.get(slot.id, ())):
            if not self.movable(occupant_index):
                continue
            occupant = self.lessons[occupant_index]
            if occupant.plan.id == lesson.plan.id:
                continue
            old_slot, old_room = occupant.slot, occupant.room
            changes.append((occupant_index, old_slot, old_room))
            self._take_out(occupant_index)
            room = self._room_for(lesson.plan, slot)
            if room is not None:
                self._place(index, slot, room)
                return _Outcome(
                    self.key(),
                    [(lesson.plan.id, slot.id)],
                    [(occupant.plan.id, old_slot.id)],
                    changes,
                )
            self._place(occupant_index, old_slot, old_room)
            changes.pop()
        self.undo(changes)
        return None


def optimise(
    snapshot,
    start,
    settings=TabuSettings(),
    clock=time.monotonic,
    progress=None,
) -> OptimiseResult:
    search = _Search(snapshot, start, settings)
    lessons = search.lessons
    slots = list(snapshot.slots)
    movable = [index for index in range(len(lessons)) if search.movable(index)]

    if not movable or not slots:
        placed = sorted(start.placed)
        unassigned = sorted(start.unassigned)
        start_breakdown = _evaluate(snapshot, start.placed, settings.weights)
        best_breakdown = _evaluate(snapshot, placed, settings.weights)
        logs = [
            _log_line(
                start_breakdown,
                best_breakdown,
                start,
                unassigned,
                0,
                "nothing_to_move",
            )
        ]
        return OptimiseResult(
            placed,
            unassigned,
            logs,
            start_breakdown,
            best_breakdown,
            0,
            [],
            "nothing_to_move",
        )

    rng = random.Random(settings.seed)
    started = clock()
    best_key = search.key()
    best = search.placed_lessons()
    tabu: dict[tuple[int, int], int] = {}
    stale = 0
    history: list[float] = []
    stopped_by = "iterations"

    for iteration in range(settings.max_iterations):
        if clock() - started >= settings.time_budget:
            stopped_by = "time"
            break
        placed_idx = sorted(
            index for index in movable if lessons[index].slot is not None
        )
        unplaced_idx = sorted(index for index in movable if lessons[index].slot is None)
        candidates = []
        for _ in range(settings.sample_size):
            roll = rng.random()
            if unplaced_idx and roll < 0.34:
                desc = ("place", rng.choice(unplaced_idx), rng.choice(slots))
            elif len(placed_idx) >= 2 and roll >= 0.75:
                i, j = rng.sample(placed_idx, 2)
                desc = ("swap", i, j)
            elif placed_idx:
                desc = ("relocate", rng.choice(placed_idx), rng.choice(slots))
            else:
                continue
            outcome = search.try_move(desc)
            if outcome is None:
                continue
            candidates.append(
                (
                    outcome.key,
                    len(candidates),
                    desc,
                    outcome.arrivals,
                    outcome.departures,
                )
            )
            search.undo(outcome.changes)

        allowed = [
            candidate
            for candidate in candidates
            if candidate[0] < best_key
            or all(tabu.get(arrival, -1) <= iteration for arrival in candidate[3])
        ]
        if allowed:
            key, _, desc, _, departures = min(
                allowed, key=lambda candidate: (candidate[0], candidate[1])
            )
            outcome = search.try_move(desc)
            assert outcome is not None
            assert outcome.key == key
            for departure in departures:
                tabu[departure] = iteration + settings.tenure
            if key < best_key:
                best_key = key
                best = search.placed_lessons()
                stale = 0
            else:
                stale += 1
        else:
            stale += 1
        history.append(best_key[1])
        if progress is not None:
            elapsed = clock() - started
            fraction = max(
                elapsed / settings.time_budget,
                (iteration + 1) / settings.max_iterations,
            )
            progress(min(1.0, fraction), best_key[1])
        if stale >= settings.max_stale:
            stopped_by = "stale"
            break

    placed = sorted(entry for entry in best if entry is not None)
    unassigned = sorted(
        lessons[index].plan.id for index, entry in enumerate(best) if entry is None
    )
    start_breakdown = _evaluate(snapshot, start.placed, settings.weights)
    best_breakdown = _evaluate(snapshot, placed, settings.weights)
    logs = [
        _log_line(
            start_breakdown,
            best_breakdown,
            start,
            unassigned,
            len(history),
            stopped_by,
        )
    ]
    return OptimiseResult(
        placed,
        unassigned,
        logs,
        start_breakdown,
        best_breakdown,
        len(history),
        history,
        stopped_by,
    )


def _evaluate(snapshot, placements, weights) -> Breakdown:
    pairs = [(plan_id, slot_id) for plan_id, slot_id, _ in placements]
    return evaluate(snapshot, pairs, weights)


def _log_line(
    start_breakdown, best_breakdown, start, unassigned, iterations, stopped_by
):
    penalty = (
        f"{start_breakdown.total:.1f} -> "
        f"{best_breakdown.total:.1f}"
    )
    return (
        f"Tabu search: penalty {penalty}, "
        f"unassigned {len(start.unassigned)} -> {len(unassigned)}, "
        f"iterations {iterations}, stopped by {stopped_by}"
    )
