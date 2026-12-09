"""Variants of a snapshot and one measured run on it.

Deliberately Django-free: the management command builds the snapshots and this
module only shrinks them and runs the placement core on the result.
"""

import math
import time
from collections import defaultdict
from dataclasses import replace

from api.services.scheduling.penalty import PenaltyWeights, evaluate
from api.services.scheduling.placement import plan_semester
from api.services.scheduling.tabu import TabuSettings, optimise

VARIANTS = ("base", "tight-rooms", "tight-slots")

MODES = ("greedy", "tabu")


def make_variant(snapshot, variant, room_ratio=0.6, max_period=4):
    """Return the snapshot itself or a copy with fewer rooms / slots."""
    if variant == "base":
        return snapshot
    if variant == "tight-rooms":
        counts = defaultdict(int)
        for room in snapshot.rooms:
            counts[room.type_id] += 1
        limits = {
            type_id: max(1, math.floor(count * room_ratio))
            for type_id, count in counts.items()
        }
        kept = defaultdict(int)
        rooms = []
        for room in snapshot.rooms:
            if kept[room.type_id] >= limits[room.type_id]:
                continue
            kept[room.type_id] += 1
            rooms.append(room)
        return replace(snapshot, rooms=tuple(rooms))
    if variant == "tight-slots":
        slots = tuple(slot for slot in snapshot.slots if slot.period <= max_period)
        return replace(snapshot, slots=slots)
    raise ValueError(f"Unknown variant: {variant!r}")


def measure(snapshot, mode, seed, budget, tenure=20, clock=time.perf_counter):
    """Run one mode on the snapshot and return a flat result row."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode!r}")

    started = clock()
    iterations = 0
    stopped_by = ""
    history = []

    if mode == "greedy":
        result = plan_semester(snapshot)
    else:
        greedy = plan_semester(snapshot)
        result = optimise(
            snapshot,
            greedy,
            TabuSettings(seed=seed, time_budget=budget, tenure=tenure),
        )
        iterations = result.iterations
        stopped_by = result.stopped_by
        history = list(result.history)

    seconds = round(clock() - started, 3)

    breakdown = evaluate(
        snapshot,
        [(plan_id, slot_id) for plan_id, slot_id, _ in result.placed],
        PenaltyWeights(),
    )

    placed = len(result.placed)
    unassigned = len(result.unassigned)
    lessons = placed + unassigned
    placed_pct = round(placed * 100 / lessons, 2) if lessons else 0.0

    return {
        "mode": mode,
        "seed": seed,
        "lessons": lessons,
        "placed": placed,
        "unassigned": unassigned,
        "placed_pct": placed_pct,
        "group_gaps": breakdown.group_gaps,
        "teacher_gaps": breakdown.teacher_gaps,
        "day_load": breakdown.day_load,
        "late": breakdown.late,
        "unwanted": breakdown.unwanted,
        "total": breakdown.total,
        "seconds": seconds,
        "iterations": iterations,
        "stopped_by": stopped_by,
        "history": history,
    }
