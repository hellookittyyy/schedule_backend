"""Unit tests for the soft-constraint penalty (plan 0007 task 2).

No database: every test builds plain ``Snapshot`` objects.
"""

import random
from collections import Counter
from datetime import date

from django.test import SimpleTestCase

from api.services.scheduling.penalty import (
    Breakdown,
    PenaltyState,
    PenaltyWeights,
    evaluate,
)
from api.services.scheduling.snapshot import LockedPlacement, TeacherUnwanted
from api.tests.test_scheduling_core import make_plan, make_snapshot, make_slot

MONDAY = date(2026, 9, 7)
TUESDAY = date(2026, 9, 8)


def make_state(plans, slots, pairs, weights=None, **snapshot_kwargs):
    snapshot = make_snapshot(plans, slots, [], **snapshot_kwargs)
    state = PenaltyState(snapshot, weights or PenaltyWeights())
    for plan, slot in pairs:
        state.add(plan, slot)
    return state


class GroupGapTests(SimpleTestCase):
    def test_gap_counts_missing_periods_between_lessons(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=4)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().group_gaps, 2)

    def test_adjacent_periods_have_no_gap(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=2)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().group_gaps, 0)

    def test_lessons_on_different_days_have_no_gap(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=TUESDAY, period=4)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().group_gaps, 0)

    def test_stream_counts_gaps_and_load_for_every_group(self):
        stream = make_plan(1, teacher_id=1, group_ids=(1, 2), stream_id=7)
        single = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=4)
        state = make_state([stream, single], [s1, s2], [(stream, s1), (single, s2)])
        breakdown = state.breakdown()
        self.assertEqual(breakdown.group_gaps, 2)
        self.assertEqual(breakdown.day_load, 5)


class TeacherGapTests(SimpleTestCase):
    def test_teacher_gap_counts_missing_periods(self):
        p1 = make_plan(1, teacher_id=5, group_id=1)
        p2 = make_plan(2, teacher_id=5, group_id=2)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=3)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        breakdown = state.breakdown()
        self.assertEqual(breakdown.teacher_gaps, 1)
        self.assertEqual(breakdown.group_gaps, 0)


class DayLoadTests(SimpleTestCase):
    def test_two_lessons_same_group_same_day_square_the_count(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=2)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().day_load, 4)

    def test_same_group_on_two_days_counts_each_day(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=TUESDAY, period=1)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().day_load, 2)


class LateTests(SimpleTestCase):
    def test_period_at_threshold_counts_and_earlier_does_not(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=2)
        s1 = make_slot(1, day=MONDAY, period=5)
        s2 = make_slot(2, day=MONDAY, period=4)
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)])
        self.assertEqual(state.breakdown().late, 1)


class UnwantedTests(SimpleTestCase):
    def test_matching_teacher_time_counts_other_teacher_does_not(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=2)
        s1 = make_slot(1, day=MONDAY, period=2)
        s2 = make_slot(2, day=MONDAY, period=2)
        unwanted = (TeacherUnwanted(teacher_id=1, weekday=MONDAY.isoweekday(), period=2),)
        state = make_state(
            [p1, p2], [s1, s2], [(p1, s1), (p2, s2)], teacher_unwanted=unwanted
        )
        self.assertEqual(state.breakdown().unwanted, 1)


class TotalTests(SimpleTestCase):
    def test_total_uses_the_configured_weights(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=4)
        weights = PenaltyWeights(
            group_gaps=10.0,
            teacher_gaps=0.0,
            day_load=0.0,
            late=0.0,
            unwanted=0.0,
        )
        state = make_state([p1, p2], [s1, s2], [(p1, s1), (p2, s2)], weights=weights)
        breakdown = state.breakdown()
        self.assertEqual(breakdown.total, 20.0)
        self.assertEqual(
            breakdown.as_dict(),
            {
                "group_gaps": 2,
                "teacher_gaps": 0,
                "day_load": 4,
                "late": 0,
                "unwanted": 0,
                "total": 20.0,
            },
        )


class EvaluateTests(SimpleTestCase):
    def test_locked_placements_are_included(self):
        p1 = make_plan(1, teacher_id=1, group_id=1)
        p2 = make_plan(2, teacher_id=2, group_id=1)
        s1 = make_slot(1, day=MONDAY, period=1)
        s2 = make_slot(2, day=MONDAY, period=4)
        snapshot = make_snapshot(
            [p1, p2],
            [s2],
            [],
            locked=(LockedPlacement(plan_id=1, slot_id=1, room_id=None),),
            locked_slots=(s1,),
        )
        breakdown = evaluate(snapshot, [(2, 2)], PenaltyWeights())
        self.assertEqual(breakdown.group_gaps, 2)
        self.assertEqual(breakdown.day_load, 4)


class IncrementalTests(SimpleTestCase):
    def test_incremental_matches_scratch_after_random_adds_and_removes(self):
        plans = [
            make_plan(
                plan_id,
                teacher_id=(plan_id - 1) // 3 + 1,
                group_id=(plan_id - 1) % 3 + 1,
            )
            for plan_id in range(1, 10)
        ]
        slots = [
            make_slot(
                slot_id,
                day=MONDAY if (slot_id - 1) // 5 == 0 else TUESDAY,
                period=(slot_id - 1) % 5 + 1,
            )
            for slot_id in range(1, 11)
        ]
        snapshot = make_snapshot(plans, slots, [])
        weights = PenaltyWeights(
            group_gaps=2.5,
            teacher_gaps=1.5,
            day_load=1.0,
            late=2.0,
            unwanted=4.0,
            late_from=4,
        )
        state = PenaltyState(snapshot, weights)
        present = Counter()
        rng = random.Random(3)
        for _ in range(200):
            plan = plans[rng.randrange(len(plans))]
            slot = slots[rng.randrange(len(slots))]
            key = (plan.id, slot.id)
            if present[key] > 0 and rng.random() < 0.5:
                state.remove(plan, slot)
                present[key] -= 1
            else:
                state.add(plan, slot)
                present[key] += 1
            placements = [
                (plan_id, slot_id)
                for (plan_id, slot_id), count in present.items()
                for _ in range(count)
            ]
            self.assertEqual(state.breakdown(), evaluate(snapshot, placements, weights))

    def test_remove_of_a_lesson_that_is_not_added_raises(self):
        plan = make_plan(1, teacher_id=1, group_id=1)
        slot = make_slot(1, day=MONDAY, period=1)
        state = make_state([plan], [slot], [])
        with self.assertRaises(ValueError):
            state.remove(plan, slot)
        state.add(plan, slot)
        state.remove(plan, slot)
        with self.assertRaises(ValueError):
            state.remove(plan, slot)


class WeightsFromConfigTests(SimpleTestCase):
    def test_non_dict_returns_defaults(self):
        self.assertEqual(PenaltyWeights.from_config(None), PenaltyWeights())
        self.assertEqual(PenaltyWeights.from_config("nonsense"), PenaltyWeights())

    def test_valid_values_are_applied(self):
        weights = PenaltyWeights.from_config({"late": 0, "late_from": 4})
        self.assertEqual(weights, PenaltyWeights(late=0.0, late_from=4))

    def test_invalid_values_and_unknown_keys_are_ignored(self):
        weights = PenaltyWeights.from_config(
            {"late": -1, "group_gaps": True, "late_from": 0, "foo": 1}
        )
        self.assertEqual(weights, PenaltyWeights())

    def test_non_finite_and_overflowing_weights_are_ignored(self):
        cases = (
            {"late": 10**309},
            {"late": float("nan")},
            {"group_gaps": float("inf")},
        )
        for value in cases:
            with self.subTest(value=value):
                weights = PenaltyWeights.from_config(value)
                self.assertIsInstance(weights, PenaltyWeights)
                self.assertEqual(weights, PenaltyWeights())


class BreakdownTests(SimpleTestCase):
    def test_as_dict_has_the_six_component_keys(self):
        breakdown = Breakdown(
            group_gaps=1,
            teacher_gaps=2,
            day_load=3,
            late=4,
            unwanted=5,
            total=6.0,
        )
        self.assertEqual(
            breakdown.as_dict(),
            {
                "group_gaps": 1,
                "teacher_gaps": 2,
                "day_load": 3,
                "late": 4,
                "unwanted": 5,
                "total": 6.0,
            },
        )
