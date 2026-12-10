"""Unit tests for the experiment helpers (plan 0011 task 1).

No database: every test builds plain ``Snapshot`` objects.
"""

from django.test import SimpleTestCase

from api.services.scheduling.experiment import measure, make_variant
from api.services.scheduling.snapshot import LockedPlacement
from api.tests.test_scheduling_core import (
    make_plan,
    make_room,
    make_snapshot,
    make_slot,
)
from api.tests.test_tabu import build_case


class MakeVariantTests(SimpleTestCase):
    def test_tight_rooms_keeps_ratio_per_type_in_order(self):
        rooms = [
            make_room(1, 1, 30),
            make_room(2, 1, 40),
            make_room(3, 2, 20),
            make_room(4, 1, 50),
            make_room(5, 2, 60),
            make_room(6, 1, 70),
            make_room(7, 1, 80),
        ]
        plans = [make_plan(1)]
        slots = [make_slot(1)]
        snapshot = make_snapshot(plans, slots, rooms)

        variant = make_variant(snapshot, "tight-rooms", room_ratio=0.6)

        self.assertEqual([room.id for room in variant.rooms], [1, 2, 3, 4])
        self.assertEqual(variant.plans, snapshot.plans)
        self.assertEqual(variant.slots, snapshot.slots)
        self.assertEqual(variant.locked, snapshot.locked)
        self.assertEqual(variant.locked_slots, snapshot.locked_slots)
        self.assertEqual(variant.warnings, snapshot.warnings)

    def test_tight_slots_drops_late_periods_and_keeps_locks(self):
        slots = [make_slot(slot_id, period=slot_id) for slot_id in range(1, 5)]
        locked_slot = slots[3]
        snapshot = make_snapshot(
            [make_plan(1)],
            slots,
            [make_room(1)],
            locked=(LockedPlacement(1, 3, 1),),
            locked_slots=(locked_slot,),
        )

        variant = make_variant(snapshot, "tight-slots", max_period=2)

        self.assertEqual([slot.period for slot in variant.slots], [1, 2])
        self.assertEqual(variant.locked, snapshot.locked)
        self.assertEqual(variant.locked_slots, (locked_slot,))
        self.assertEqual(variant.rooms, snapshot.rooms)

    def test_unknown_variant_raises(self):
        snapshot = make_snapshot([make_plan(1)], [make_slot(1)], [make_room(1)])

        with self.assertRaises(ValueError):
            make_variant(snapshot, "unknown")


class MeasureTests(SimpleTestCase):
    def test_greedy_row_on_a_tiny_case(self):
        snapshot = make_snapshot(
            [make_plan(1, audience=10)],
            [make_slot(1)],
            [make_room(1, capacity=30)],
        )

        row = measure(snapshot, "greedy", seed=1, budget=1)

        self.assertEqual(row["mode"], "greedy")
        self.assertEqual(row["iterations"], 0)
        self.assertEqual(row["stopped_by"], "")
        self.assertEqual(row["history"], [])
        self.assertEqual(row["placed"] + row["unassigned"], row["lessons"])
        self.assertEqual(row["placed"], 1)
        self.assertEqual(row["lessons"], 1)
        self.assertEqual(row["placed_pct"], 100.0)

    def test_greedy_counts_unplaced_lessons(self):
        snapshot = make_snapshot(
            [make_plan(1, remaining=3)],
            [make_slot(1)],
            [make_room(1)],
        )

        row = measure(snapshot, "greedy", seed=1, budget=0)

        self.assertEqual(
            (row["placed"], row["unassigned"], row["lessons"], row["placed_pct"]),
            (1, 2, 3, 33.33),
        )

    def test_tabu_never_worse_than_its_greedy_start(self):
        snapshot = build_case()
        greedy = measure(snapshot, "greedy", seed=1, budget=60)
        tabu = measure(snapshot, "tabu", seed=1, budget=60)

        self.assertEqual(tabu["unassigned"], greedy["unassigned"])
        self.assertLessEqual(tabu["total"], greedy["total"])
        self.assertEqual(len(tabu["history"]), tabu["iterations"])
        self.assertGreater(tabu["iterations"], 0)

    def test_unknown_mode_raises(self):
        snapshot = make_snapshot([make_plan(1)], [make_slot(1)], [make_room(1)])

        with self.assertRaises(ValueError):
            measure(snapshot, "unknown", seed=1, budget=1)
