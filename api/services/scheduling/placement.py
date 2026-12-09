"""First-fit placement over a snapshot, backed by one occupancy ledger."""

import math
from dataclasses import dataclass

from api.services.scheduling.ledger import OccupancyLedger


@dataclass
class PlacementResult:
    placed: list[tuple[int, int, int]]
    unassigned: list[int]
    logs: list[str]


def plan_semester(snapshot, progress=None) -> PlacementResult:
    schedulable = [plan for plan in snapshot.plans if plan.remaining > 0]
    result = PlacementResult(placed=[], unassigned=[], logs=[])
    if not schedulable:
        return result

    total_lessons = sum(max(1, plan.remaining) for plan in schedulable)
    days = len({slot.date for slot in snapshot.slots}) or 1
    daily_limit = math.ceil(total_lessons / days)
    result.logs.append(
        f"Daily balance limit set to: {daily_limit} "
        f"(Lessons: {total_lessons}, Days: {days})"
    )

    ledger = OccupancyLedger(snapshot, daily_limit)
    ledger.book_locked()

    leaders = {chain.leader_id for chain in snapshot.chains}
    followers = {chain.follower_id for chain in snapshot.chains}
    ordered = sorted(
        schedulable,
        key=lambda plan: (
            0 if plan.id in leaders else 1 if plan.id in followers else 2,
            0 if plan.stream_id is not None else 1,
            0 if plan.room_type_id is not None else 1,
            -plan.remaining,
        ),
    )

    total = sum(plan.remaining for plan in ordered)
    done = 0
    max_iterations = max(plan.remaining for plan in ordered)
    for index in range(max_iterations):
        for plan in ordered:
            if index >= plan.remaining:
                continue

            found = _find_slot_and_room(snapshot, ledger, plan, False)
            if found is None:
                found = _find_slot_and_room(snapshot, ledger, plan, True)

            if found is None:
                result.unassigned.append(plan.id)
                result.logs.append(
                    f"Warning: No slot found for {plan.label} "
                    f"(lesson {index + 1}). Added to Unassigned."
                )
            else:
                slot, room = found
                ledger.book(plan, slot, room)
                result.placed.append((plan.id, slot.id, room.id))

            done += 1
            if progress is not None:
                progress(done, total)

    status = (
        "completed successfully"
        if not result.unassigned
        else f"completed with {len(result.unassigned)} unassigned lessons"
    )
    result.logs.append(f"Generation {status}. Created: {len(result.placed)}")
    return result


def _find_slot_and_room(snapshot, ledger, plan, ignore_daily_balance):
    for slot in snapshot.slots:
        if not ledger.fits(plan, slot, ignore_daily_balance=ignore_daily_balance):
            continue
        room = choose_room(snapshot, ledger, plan, slot)
        if room is not None:
            return slot, room
    return None


def choose_room(snapshot, ledger, plan, slot):
    candidates = []
    for room in snapshot.rooms:
        if plan.room_type_id is not None and room.type_id != plan.room_type_id:
            continue
        if room.capacity < plan.audience:
            continue
        if not ledger.room_free(room, slot):
            continue
        candidates.append(room)
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda room: (
            ledger.room_day_count(room.id, slot.date),
            room.capacity,
            room.id,
        ),
    )
