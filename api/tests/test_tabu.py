"""Unit tests for the tabu optimiser (plan 0007 task 3).

No database: every test builds plain ``Snapshot`` objects.
"""

import dataclasses
import itertools
import random
from datetime import date, timedelta

from django.test import SimpleTestCase

from api.services.scheduling.ledger import OccupancyLedger
from api.services.scheduling.penalty import evaluate
from api.services.scheduling.placement import plan_semester
from api.services.scheduling.snapshot import (
    Chain,
    DayOff,
    LockedPlacement,
    MaxDaily,
    TimeBlock,
    TeacherUnwanted,
)
from api.services.scheduling.tabu import TabuSettings, _Search, optimise
from api.tests.test_scheduling_core import (
    make_plan,
    make_room,
    make_snapshot,
    make_slot,
)

MONDAY = date(2026, 9, 7)
LOCKED_SLOT_ID = 6


def build_case(rng_seed=7):
    rng = random.Random(rng_seed)
    rooms = [
        make_room(1, 1, 30),
        make_room(2, 1, 40),
        make_room(3, 2, 20),
        make_room(4, 2, 60),
    ]
    slots = []
    slot_id = 1
    for week in range(2):
        for weekday in range(1, 6):
            day = MONDAY + timedelta(days=week * 7 + weekday - 1)
            for period in range(1, 5):
                slots.append(make_slot(slot_id, day, period))
                slot_id += 1

    plans = []
    plan_id = 1
    for group_id in range(1, 6):
        for offset in range(4):
            remaining = rng.randint(2, 3)
            teacher_id = rng.randint(1, 6)
            room_type_id = rng.choice((1, 2)) if offset == 2 else None
            audience = rng.randint(5, 30)
            if room_type_id == 2:
                audience = min(audience, 20)
            plans.append(
                make_plan(
                    plan_id,
                    teacher_id=teacher_id,
                    group_id=group_id,
                    audience=audience,
                    room_type_id=room_type_id,
                    remaining=remaining,
                    group_ids=(group_id,),
                )
            )
            plan_id += 1

    return make_snapshot(
        plans,
        slots,
        rooms,
        day_offs=(DayOff("group", 5, (1,)),),
        time_blocks=(TimeBlock("teacher", 6, ((1, (1,)),)),),
        max_daily=(MaxDaily("group", 5, 2),),
        locked=(LockedPlacement(1, LOCKED_SLOT_ID, 1),),
        teacher_unwanted=(
            TeacherUnwanted(3, 1, 4),
            TeacherUnwanted(4, 2, 3),
            TeacherUnwanted(5, 3, 2),
        ),
    )


def known_case():
    plans = [
        make_plan(1, teacher_id=1, group_id=1, remaining=1),
        make_plan(2, teacher_id=2, group_id=1, remaining=1),
    ]
    slots = [
        make_slot(1, MONDAY, 1),
        make_slot(2, MONDAY, 2),
        make_slot(3, MONDAY, 3),
    ]
    return make_snapshot(
        plans,
        slots,
        [make_room(1)],
        time_blocks=(TimeBlock("teacher", 2, ((1, (2,)),)),),
    )


def ejection_case():
    plans = [
        make_plan(1, teacher_id=1, group_id=1, remaining=1),
        make_plan(2, teacher_id=2, group_id=1, remaining=1),
    ]
    slots = [make_slot(1, MONDAY, 1), make_slot(2, MONDAY, 2)]
    return make_snapshot(
        plans,
        slots,
        [make_room(1)],
        time_blocks=(TimeBlock("teacher", 2, ((1, (2,)),)),),
    )


def assert_valid(snapshot, placed):
    ledger = OccupancyLedger(snapshot, 10**9)
    ledger.book_locked()
    plans = {plan.id: plan for plan in snapshot.plans}
    slots = {slot.id: slot for slot in snapshot.slots}
    rooms = {room.id: room for room in snapshot.rooms}
    ordered = sorted(
        placed,
        key=lambda entry: (slots[entry[1]].date, slots[entry[1]].period, entry[0]),
    )
    for plan_id, slot_id, room_id in ordered:
        plan = plans[plan_id]
        slot = slots[slot_id]
        room = rooms[room_id]
        assert ledger.violations(plan, slot, ignore_daily_balance=True) == []
        assert ledger.room_violations(plan, room, slot) == []
        ledger.book(plan, slot, room)


class TabuTests(SimpleTestCase):
    def test_result_is_valid(self):
        case = build_case()
        start = plan_semester(case)
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=300, time_budget=60),
        )
        assert_valid(case, result.placed)

    def test_never_worse_than_start(self):
        case = build_case()
        start = plan_semester(case)
        result = optimise(
            case,
            start,
            TabuSettings(seed=2, max_iterations=100, time_budget=60),
        )
        self.assertLessEqual(
            (len(result.unassigned), result.best.total),
            (len(start.unassigned), result.start.total),
        )
        self.assertEqual(
            len(result.placed) + len(result.unassigned),
            len(start.placed) + len(start.unassigned),
        )

    def test_improves_known_case(self):
        case = known_case()
        start = plan_semester(case)
        self.assertEqual(start.unassigned, [])
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=200, time_budget=60),
        )
        self.assertEqual(result.best.group_gaps, 0)
        self.assertLess(result.best.total, result.start.total)

    def test_places_lesson_greedy_could_not(self):
        case = ejection_case()
        start = plan_semester(case)
        self.assertEqual(start.unassigned, [2])
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=200, time_budget=60),
        )
        self.assertEqual(result.unassigned, [])
        assert_valid(case, result.placed)

    def test_deterministic(self):
        case = build_case()
        settings = TabuSettings(seed=5, max_iterations=100, time_budget=60)
        first = optimise(case, plan_semester(case), settings)
        second = optimise(case, plan_semester(case), settings)
        self.assertEqual(first.placed, second.placed)
        self.assertEqual(first.unassigned, second.unassigned)
        self.assertEqual(first.history, second.history)

    def test_locked_lessons_untouched(self):
        case = build_case()
        start = plan_semester(case)
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=100, time_budget=60),
        )
        self.assertNotIn(
            (1, LOCKED_SLOT_ID),
            {(plan_id, slot_id) for plan_id, slot_id, _ in result.placed},
        )
        assert_valid(case, result.placed)

    def test_chain_plans_untouched(self):
        case = build_case()
        chained = make_snapshot(
            case.plans,
            case.slots,
            case.rooms,
            day_offs=case.day_offs,
            time_blocks=case.time_blocks,
            max_daily=case.max_daily,
            chains=(Chain(1, 5, 0),),
            locked=case.locked,
            teacher_unwanted=case.teacher_unwanted,
        )
        start = plan_semester(chained)
        result = optimise(
            chained,
            start,
            TabuSettings(seed=1, max_iterations=100, time_budget=60),
        )
        for plan_id in (1, 5):
            before = [entry for entry in sorted(start.placed) if entry[0] == plan_id]
            after = [entry for entry in sorted(result.placed) if entry[0] == plan_id]
            self.assertEqual(before, after)

    def test_history_and_best_breakdown(self):
        case = known_case()
        start = plan_semester(case)
        self.assertEqual(start.unassigned, [])
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=200, time_budget=60),
        )
        self.assertEqual(result.history, sorted(result.history, reverse=True))
        self.assertEqual(len(result.history), result.iterations)
        self.assertEqual(result.history[-1], result.best.total)
        expected = evaluate(
            case,
            [(plan_id, slot_id) for plan_id, slot_id, _ in result.placed],
            TabuSettings().weights,
        )
        self.assertEqual(result.best, expected)

    def test_history_can_rise_when_a_place_beats_a_soft_gain(self):
        case = ejection_case()
        start = plan_semester(case)
        result = optimise(
            case,
            start,
            TabuSettings(seed=1, max_iterations=200, time_budget=60),
        )
        self.assertEqual(result.history[0], result.start.total)
        self.assertGreater(result.history[-1], result.start.total)
        self.assertEqual(result.unassigned, [])

    def test_stops_by_time(self):
        case = build_case()
        start = plan_semester(case)
        ticks = itertools.chain([0.0], itertools.repeat(100.0))
        result = optimise(
            case,
            start,
            TabuSettings(time_budget=10, max_iterations=100),
            clock=lambda: next(ticks),
        )
        self.assertEqual(result.stopped_by, "time")
        self.assertEqual(result.iterations, 0)
        self.assertEqual(result.history, [])
        self.assertEqual(result.placed, sorted(start.placed))
        self.assertEqual(result.unassigned, sorted(start.unassigned))

    def test_nothing_to_move(self):
        plans = [
            make_plan(1, teacher_id=1, remaining=1),
            make_plan(2, teacher_id=2, remaining=1),
        ]
        slots = [make_slot(1), make_slot(2)]
        rooms = [make_room(1), make_room(2)]
        case = make_snapshot(plans, slots, rooms, chains=(Chain(1, 2, 0),))
        start = plan_semester(case)
        result = optimise(case, start)
        self.assertEqual(result.stopped_by, "nothing_to_move")
        self.assertEqual(result.placed, sorted(start.placed))
        self.assertEqual(result.unassigned, sorted(start.unassigned))
        self.assertEqual(result.iterations, 0)

    def test_same_plan_ejection_does_not_duplicate(self):
        snap = make_snapshot(
            [make_plan(1, teacher_id=1, group_id=1, remaining=2)],
            [make_slot(1)],
            [make_room(1), make_room(2)],
        )
        result = optimise(
            snap,
            plan_semester(snap),
            TabuSettings(seed=1, max_iterations=50, time_budget=60),
        )
        self.assertEqual(result.placed, [(1, 1, 1)])
        self.assertEqual(result.unassigned, [1])
        assert_valid(snap, result.placed)

    def test_no_duplicate_plan_slot_pairs_with_unplaced(self):
        case = build_case(7)
        case = dataclasses.replace(case, slots=case.slots[:10])
        self.assertIn(LOCKED_SLOT_ID, {slot.id for slot in case.slots})
        start = plan_semester(case)
        self.assertGreaterEqual(len(start.unassigned), 2)
        result = optimise(
            case,
            start,
            TabuSettings(seed=7, max_iterations=300, time_budget=60),
        )
        assert_valid(case, result.placed)
        pairs = [(plan_id, slot_id) for plan_id, slot_id, _ in result.placed]
        self.assertEqual(len(pairs), len(set(pairs)))

    def test_place_skips_same_plan_ejection(self):
        snap = make_snapshot(
            [make_plan(1, teacher_id=1, group_id=1, remaining=2)],
            [make_slot(1)],
            [make_room(1), make_room(2)],
        )
        search = _Search(snap, plan_semester(snap), TabuSettings(seed=1))
        unplaced = next(
            index for index, lesson in enumerate(search.lessons) if lesson.slot is None
        )
        before = search.placed_lessons()
        self.assertIsNone(search.try_move(("place", unplaced, snap.slots[0])))
        self.assertEqual(search.placed_lessons(), before)
        self.assertIsNone(search.lessons[unplaced].slot)


class TabuProgressTests(SimpleTestCase):
    def test_progress_per_iteration(self):
        case = build_case()
        start = plan_semester(case)
        settings = TabuSettings(seed=1, max_iterations=50, time_budget=60)
        calls = []
        result = optimise(
            case,
            start,
            settings,
            progress=lambda fraction, best: calls.append((fraction, best)),
        )
        plain = optimise(case, start, settings)
        self.assertEqual(len(calls), result.iterations)
        fractions = [fraction for fraction, _ in calls]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(all(0 < fraction <= 1 for fraction in fractions))
        self.assertEqual([best for _, best in calls], result.history)
        self.assertEqual(result.placed, plain.placed)
        self.assertEqual(result.history, plain.history)
