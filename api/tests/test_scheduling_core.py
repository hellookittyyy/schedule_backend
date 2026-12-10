"""Unit tests for the pure placement core (plan 0002 phase 2).

No database: every test builds plain ``Snapshot`` objects.
"""

from datetime import date

from django.test import SimpleTestCase

from api.services.scheduling.ledger import OccupancyLedger
from api.services.scheduling.placement import plan_semester
from api.services.scheduling.snapshot import (
    Chain,
    DayOff,
    LockedPlacement,
    MaxDaily,
    PlanSpec,
    RoomSpec,
    SlotSpec,
    Snapshot,
    TimeBlock,
)

MONDAY = date(2026, 9, 7)
TUESDAY = date(2026, 9, 8)


def make_slot(slot_id, day=MONDAY, period=1):
    return SlotSpec(id=slot_id, date=day, period=period, weekday=day.isoweekday())


def make_room(room_id, type_id=1, capacity=30):
    return RoomSpec(id=room_id, type_id=type_id, capacity=capacity)


def make_plan(
    plan_id,
    teacher_id=1,
    group_id=None,
    stream_id=None,
    group_ids=None,
    audience=10,
    room_type_id=None,
    remaining=1,
    is_exam=False,
    label=None,
):
    if group_ids is None:
        group_ids = (group_id,) if group_id is not None else ()
    return PlanSpec(
        id=plan_id,
        teacher_id=teacher_id,
        group_id=group_id,
        stream_id=stream_id,
        group_ids=tuple(group_ids),
        audience=audience,
        room_type_id=room_type_id,
        remaining=remaining,
        is_exam=is_exam,
        label=label or f"Plan {plan_id}",
    )


def make_snapshot(plans, slots, rooms, **kwargs):
    return Snapshot(
        plans=tuple(plans),
        slots=tuple(slots),
        rooms=tuple(rooms),
        **kwargs,
    )


def make_ledger(plans, slots, rooms, daily_limit=1000, **kwargs):
    return OccupancyLedger(make_snapshot(plans, slots, rooms, **kwargs), daily_limit)


class LedgerPredicateTests(SimpleTestCase):
    def test_teacher_conflict(self):
        s1, s2 = make_slot(1), make_slot(2, period=2)
        a = make_plan(1, teacher_id=7, group_id=1)
        b = make_plan(2, teacher_id=7, group_id=2)
        ledger = make_ledger([a, b], [s1, s2], [])

        self.assertTrue(ledger.fits(a, s1))
        ledger.book(a, s1, None)
        self.assertFalse(ledger.fits(b, s1))
        self.assertTrue(ledger.fits(b, s2))

    def test_group_conflict_with_stream_plan(self):
        slot = make_slot(1)
        group_plan = make_plan(1, teacher_id=1, group_id=5)
        stream_plan = make_plan(2, teacher_id=2, stream_id=10, group_ids=(5, 6))

        ledger = make_ledger([group_plan, stream_plan], [slot], [])
        ledger.book(stream_plan, slot, None)
        self.assertFalse(ledger.fits(group_plan, slot))

        ledger = make_ledger([group_plan, stream_plan], [slot], [])
        ledger.book(group_plan, slot, None)
        self.assertFalse(ledger.fits(stream_plan, slot))

    def test_stream_conflict_without_groups(self):
        slot = make_slot(1)
        a = make_plan(1, teacher_id=1, stream_id=20, group_ids=())
        b = make_plan(2, teacher_id=2, stream_id=20, group_ids=())
        ledger = make_ledger([a, b], [slot], [])

        ledger.book(a, slot, None)
        self.assertFalse(ledger.fits(b, slot))

    def test_day_off_per_scope(self):
        slot = make_slot(1)
        group_plan = make_plan(1, teacher_id=1, group_id=1)
        other_group = make_plan(2, teacher_id=9, group_id=2)
        teacher_plan = make_plan(3, teacher_id=2, group_id=3)
        stream_plan = make_plan(4, teacher_id=4, stream_id=30, group_ids=(4,))
        free_plan = make_plan(5, teacher_id=5, group_id=5)
        ledger = make_ledger(
            [group_plan, other_group, teacher_plan, stream_plan, free_plan],
            [slot],
            [],
            day_offs=(
                DayOff("group", 1, (1,)),
                DayOff("teacher", 2, (1,)),
                DayOff("stream", 30, (1,)),
            ),
        )

        self.assertFalse(ledger.fits(group_plan, slot))
        self.assertTrue(ledger.fits(other_group, slot))
        self.assertFalse(ledger.fits(teacher_plan, slot))
        self.assertFalse(ledger.fits(stream_plan, slot))
        self.assertTrue(ledger.fits(free_plan, slot))

    def test_time_block_per_scope(self):
        monday_1 = make_slot(1, period=1)
        monday_2 = make_slot(2, period=2)
        monday_3 = make_slot(3, period=3)
        monday_4 = make_slot(4, period=4)
        tuesday_2 = make_slot(5, day=TUESDAY, period=2)

        group_plan = make_plan(1, teacher_id=1, group_id=1)
        teacher_plan = make_plan(2, teacher_id=2, group_id=3)
        stream_plan = make_plan(3, teacher_id=3, stream_id=30, group_ids=(4,))
        ledger = make_ledger(
            [group_plan, teacher_plan, stream_plan],
            [monday_1, monday_2, monday_3, monday_4, tuesday_2],
            [],
            time_blocks=(
                TimeBlock("group", 1, ((1, (2, 3)),)),
                TimeBlock("teacher", 2, ((1, (4,)),)),
                TimeBlock("stream", 30, ((1, (1,)),)),
            ),
        )

        self.assertTrue(ledger.fits(group_plan, monday_1))
        self.assertFalse(ledger.fits(group_plan, monday_2))
        self.assertFalse(ledger.fits(group_plan, monday_3))
        self.assertTrue(ledger.fits(group_plan, tuesday_2))

        self.assertTrue(ledger.fits(teacher_plan, monday_3))
        self.assertFalse(ledger.fits(teacher_plan, monday_4))

        self.assertFalse(ledger.fits(stream_plan, monday_1))
        self.assertTrue(ledger.fits(stream_plan, monday_2))

    def test_exam_one_per_group_per_day(self):
        mon_1 = make_slot(1, period=1)
        mon_2 = make_slot(2, period=2)
        tue_1 = make_slot(3, day=TUESDAY, period=1)

        exam_a = make_plan(1, teacher_id=1, group_id=1, is_exam=True)
        exam_b = make_plan(2, teacher_id=2, group_id=1, is_exam=True)
        exam_c = make_plan(3, teacher_id=3, group_id=2, is_exam=True)
        plain = make_plan(4, teacher_id=4, group_id=1)
        stream_exam = make_plan(
            5, teacher_id=5, stream_id=10, group_ids=(1, 2), is_exam=True
        )
        exam_d = make_plan(6, teacher_id=6, group_id=3, is_exam=True)

        ledger = make_ledger(
            [exam_a, exam_b, exam_c, plain, stream_exam, exam_d],
            [mon_1, mon_2, tue_1],
            [],
        )

        ledger.book(exam_a, mon_1, None)
        self.assertFalse(ledger.fits(exam_b, mon_2))
        self.assertTrue(ledger.fits(exam_c, mon_2))
        self.assertTrue(ledger.fits(plain, mon_2))

        ledger.book(stream_exam, tue_1, None)
        self.assertFalse(ledger.fits(exam_b, tue_1))
        self.assertTrue(ledger.fits(exam_d, tue_1))


class DailyLimitTests(SimpleTestCase):
    def test_group_scope_counts_group_and_stream_plans_once(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        group_a = make_plan(1, teacher_id=1, group_id=1)
        group_b = make_plan(2, teacher_id=2, group_id=1)
        stream_plan = make_plan(3, teacher_id=3, stream_id=10, group_ids=(1, 2))
        other_group = make_plan(4, teacher_id=4, group_id=2)
        ledger = make_ledger(
            [group_a, group_b, stream_plan, other_group],
            [s1, s2],
            [],
            max_daily=(MaxDaily("group", 1, 1),),
        )

        ledger.book(group_a, s1, None)
        self.assertFalse(ledger.fits(group_b, s2))
        self.assertFalse(ledger.fits(stream_plan, s2))
        self.assertTrue(ledger.fits(other_group, s2))

    def test_stream_scope_counts_only_its_own_plans(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        stream_a = make_plan(1, teacher_id=1, stream_id=10, group_ids=(1, 2))
        stream_b = make_plan(2, teacher_id=2, stream_id=10, group_ids=(3, 4))
        group_plan = make_plan(3, teacher_id=3, group_id=1)
        ledger = make_ledger(
            [stream_a, stream_b, group_plan],
            [s1, s2],
            [],
            max_daily=(MaxDaily("stream", 10, 1),),
        )

        ledger.book(stream_a, s1, None)
        self.assertFalse(ledger.fits(stream_b, s2))
        self.assertTrue(ledger.fits(group_plan, s2))

    def test_teacher_scope(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        first = make_plan(1, teacher_id=7, group_id=1)
        second = make_plan(2, teacher_id=7, group_id=2)
        other = make_plan(3, teacher_id=8, group_id=3)
        ledger = make_ledger(
            [first, second, other],
            [s1, s2],
            [],
            max_daily=(MaxDaily("teacher", 7, 1),),
        )

        ledger.book(first, s1, None)
        self.assertFalse(ledger.fits(second, s2))
        self.assertTrue(ledger.fits(other, s2))

    def test_room_scope_blocks_only_that_room(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        tuesday = make_slot(3, day=TUESDAY, period=1)
        room_one, room_two = make_room(1), make_room(2)
        first = make_plan(1, teacher_id=1, group_id=1)
        second = make_plan(2, teacher_id=2, group_id=2)
        ledger = make_ledger(
            [first, second],
            [s1, s2, tuesday],
            [room_one, room_two],
            max_daily=(MaxDaily("room", 1, 1),),
        )

        ledger.book(first, s1, room_one)
        self.assertFalse(ledger.room_free(room_one, s2))
        self.assertTrue(ledger.room_free(room_two, s2))
        self.assertTrue(ledger.room_free(room_one, tuesday))
        self.assertTrue(ledger.fits(second, s2))

    def test_locked_slotted_lesson_counts_once(self):
        s1 = make_slot(1, period=1)
        s2 = make_slot(2, period=2)
        s3 = make_slot(3, period=3)
        tuesday = make_slot(4, day=TUESDAY, period=1)
        room = make_room(1)
        locked_plan = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        second = make_plan(2, teacher_id=2, group_id=1)
        third = make_plan(3, teacher_id=3, group_id=1)
        ledger = make_ledger(
            [locked_plan, second, third],
            [s1, s2, s3, tuesday],
            [room],
            max_daily=(MaxDaily("group", 1, 2),),
            locked=(LockedPlacement(1, s1.id, room.id),),
        )

        ledger.book_locked()
        self.assertEqual(ledger.room_day_count(room.id, MONDAY), 1)
        self.assertTrue(ledger.fits(second, s2))

        ledger.book(second, s2, None)
        self.assertFalse(ledger.fits(third, s3))
        self.assertTrue(ledger.fits(third, tuesday))


class DailyBalanceTests(SimpleTestCase):
    def test_first_pass_blocks_second_pass_allows(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        first = make_plan(1, teacher_id=1, group_id=1)
        second = make_plan(2, teacher_id=2, group_id=2)
        ledger = make_ledger([first, second], [s1, s2], [], daily_limit=1)

        ledger.book(first, s1, None)
        self.assertFalse(ledger.fits(second, s2))
        self.assertTrue(ledger.fits(second, s2, ignore_daily_balance=True))

    def test_second_pass_ignores_only_daily_balance(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        first = make_plan(1, teacher_id=7, group_id=1)
        second = make_plan(2, teacher_id=7, group_id=2)
        ledger = make_ledger(
            [first, second],
            [s1, s2],
            [],
            daily_limit=1,
            max_daily=(MaxDaily("teacher", 7, 1),),
        )

        ledger.book(first, s1, None)
        self.assertFalse(ledger.fits(second, s2, ignore_daily_balance=True))

    def test_second_pass_ignores_daily_balance_but_not_teacher_conflict(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        first = make_plan(1, teacher_id=1, group_id=1)
        second = make_plan(2, teacher_id=1, group_id=2)
        ledger = make_ledger([first, second], [s1, s2], [], daily_limit=1)

        ledger.book(first, s1, None)
        self.assertFalse(ledger.fits(second, s1, ignore_daily_balance=True))
        self.assertTrue(ledger.fits(second, s2, ignore_daily_balance=True))


class PlacementDailyBalanceTests(SimpleTestCase):
    def test_second_pass_places_lesson_at_limit(self):
        mon, tue = make_slot(1), make_slot(2, day=TUESDAY)
        room_one, room_two = make_room(1), make_room(2)
        locked_a = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        locked_b = make_plan(2, teacher_id=2, group_id=2, remaining=0)
        target = make_plan(3, teacher_id=3, group_id=3, remaining=1)
        snapshot = make_snapshot(
            [locked_a, locked_b, target],
            [mon, tue],
            [room_one, room_two],
            locked=(
                LockedPlacement(1, mon.id, room_one.id),
                LockedPlacement(2, tue.id, room_two.id),
            ),
        )

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [(3, mon.id, room_two.id)])
        self.assertEqual(result.unassigned, [])

    def test_second_pass_keeps_teacher_conflict(self):
        mon, tue = make_slot(1), make_slot(2, day=TUESDAY)
        room = make_room(1)
        locked_a = make_plan(1, teacher_id=3, group_id=1, remaining=0)
        locked_b = make_plan(2, teacher_id=2, group_id=2, remaining=0)
        target = make_plan(3, teacher_id=3, group_id=3, remaining=1)
        snapshot = make_snapshot(
            [locked_a, locked_b, target],
            [mon, tue],
            [room],
            locked=(
                LockedPlacement(1, mon.id, None),
                LockedPlacement(2, tue.id, None),
            ),
        )

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [(3, tue.id, room.id)])
        self.assertEqual(result.unassigned, [])


class LockedPlacementTests(SimpleTestCase):
    def test_locked_lesson_booked_before_placement(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room = make_room(1)
        locked_plan = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        target = make_plan(2, teacher_id=2, group_id=2, remaining=1)
        snapshot = make_snapshot(
            [locked_plan, target],
            [s1, s2],
            [room],
            locked=(LockedPlacement(1, s1.id, room.id),),
        )

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [(2, s2.id, room.id)])
        self.assertEqual(result.unassigned, [])

    def test_unavailable_locked_slot_counts_toward_day_load(self):
        available = make_slot(2, period=2)
        unavailable = make_slot(1, period=1)
        locked_plan = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        candidate = make_plan(2, teacher_id=2, group_id=2, remaining=1)
        snapshot = make_snapshot(
            [locked_plan, candidate],
            [available],
            [],
            locked=(LockedPlacement(1, unavailable.id, None),),
            locked_slots=(unavailable,),
        )
        ledger = OccupancyLedger(snapshot, daily_limit=1)

        ledger.book_locked()

        self.assertEqual(ledger.latest_slot(1), unavailable)
        self.assertFalse(ledger.fits(candidate, available))
        self.assertTrue(ledger.fits(candidate, available, ignore_daily_balance=True))

    def test_unplaced_locked_lesson_occupies_nothing(self):
        slot = make_slot(1)
        locked_plan = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        candidate = make_plan(2, teacher_id=1, group_id=2, remaining=1)
        snapshot = make_snapshot(
            [locked_plan, candidate],
            [slot],
            [],
            locked=(LockedPlacement(1, None, None),),
        )
        ledger = OccupancyLedger(snapshot, daily_limit=1)

        ledger.book_locked()

        self.assertIsNone(ledger.latest_slot(1))
        self.assertTrue(ledger.fits(candidate, slot))


class ChainTests(SimpleTestCase):
    def test_gap_zero_requires_same_slot(self):
        leader = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        follower = make_plan(2, teacher_id=2, group_id=2)
        same, other = make_slot(1), make_slot(2, period=2)
        ledger = make_ledger(
            [leader, follower],
            [same],
            [],
            chains=(Chain(1, 2, 0),),
            locked=(LockedPlacement(1, same.id, None),),
        )
        ledger.book_locked()

        self.assertTrue(ledger.fits(follower, same))
        self.assertFalse(ledger.fits(follower, other))

    def test_gap_one_requires_next_period_same_day(self):
        leader = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        follower = make_plan(2, teacher_id=2, group_id=2)
        leader_slot = make_slot(1, period=2)
        next_period = make_slot(2, period=3)
        same_period = make_slot(3, period=2)
        earlier = make_slot(4, period=1)
        next_day = make_slot(5, day=TUESDAY, period=3)
        ledger = make_ledger(
            [leader, follower],
            [leader_slot, next_period, same_period, earlier, next_day],
            [],
            chains=(Chain(1, 2, 1),),
            locked=(LockedPlacement(1, leader_slot.id, None),),
        )
        ledger.book_locked()

        self.assertTrue(ledger.fits(follower, next_period))
        self.assertFalse(ledger.fits(follower, same_period))
        self.assertFalse(ledger.fits(follower, earlier))
        self.assertFalse(ledger.fits(follower, next_day))

    def test_gap_one_uses_leader_latest_slot(self):
        leader = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        follower = make_plan(2, teacher_id=2, group_id=2)
        early = make_slot(1, period=1)
        late = make_slot(2, period=2)
        after_late = make_slot(3, period=3)
        after_early = make_slot(4, period=2)
        ledger = make_ledger(
            [leader, follower],
            [early, late, after_late, after_early],
            [],
            chains=(Chain(1, 2, 1),),
            locked=(
                LockedPlacement(1, early.id, None),
                LockedPlacement(1, late.id, None),
            ),
        )
        ledger.book_locked()

        self.assertTrue(ledger.fits(follower, after_late))
        self.assertFalse(ledger.fits(follower, after_early))

    def test_gap_two(self):
        leader = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        follower = make_plan(2, teacher_id=2, group_id=2)
        leader_slot = make_slot(1, period=1)
        too_close = make_slot(2, period=3)
        far_enough = make_slot(3, period=4)
        later_day = make_slot(4, day=TUESDAY, period=1)
        ledger = make_ledger(
            [leader, follower],
            [leader_slot, too_close, far_enough, later_day],
            [],
            chains=(Chain(1, 2, 2),),
            locked=(LockedPlacement(1, leader_slot.id, None),),
        )
        ledger.book_locked()

        self.assertFalse(ledger.fits(follower, too_close))
        self.assertTrue(ledger.fits(follower, far_enough))
        self.assertTrue(ledger.fits(follower, later_day))

    def test_follower_with_two_leaders_must_satisfy_both(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room = make_room(1)
        leader_a = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        leader_b = make_plan(2, teacher_id=2, group_id=2, remaining=0)
        follower = make_plan(3, teacher_id=3, group_id=3, remaining=1)
        snapshot = make_snapshot(
            [leader_a, leader_b, follower],
            [s1, s2],
            [room],
            chains=(Chain(1, 3, 0), Chain(2, 3, 0)),
            locked=(
                LockedPlacement(1, s1.id, None),
                LockedPlacement(2, s2.id, None),
            ),
        )

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [])
        self.assertEqual(result.unassigned, [3])

    def test_follower_without_leader_lesson_is_unplaced(self):
        slot = make_slot(1)
        room = make_room(1)
        follower = make_plan(3, teacher_id=3, group_id=3, remaining=1)
        snapshot = make_snapshot(
            [follower],
            [slot],
            [room],
            chains=(Chain(1, 3, 0),),
        )

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [])
        self.assertEqual(result.unassigned, [3])


class RoomChoiceTests(SimpleTestCase):
    def test_least_used_room_that_day_wins(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room_one, room_two = make_room(1), make_room(2)
        blocker = make_plan(1, teacher_id=1, group_id=1, remaining=1)
        target = make_plan(2, teacher_id=1, group_id=2, remaining=1)
        snapshot = make_snapshot([blocker, target], [s1, s2], [room_one, room_two])

        result = plan_semester(snapshot)

        self.assertEqual(
            result.placed,
            [(1, s1.id, room_one.id), (2, s2.id, room_two.id)],
        )

    def test_smallest_capacity_then_lowest_id(self):
        slot = make_slot(1)
        rooms = [make_room(1, capacity=30), make_room(2, capacity=10), make_room(3, capacity=10)]
        plan = make_plan(1, teacher_id=1, group_id=1, audience=5, remaining=1)
        snapshot = make_snapshot([plan], [slot], rooms)

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [(1, slot.id, 2)])

    def test_room_type_and_capacity_filter(self):
        slot = make_slot(1)
        rooms = [
            make_room(1, type_id=1, capacity=100),
            make_room(2, type_id=2, capacity=10),
            make_room(3, type_id=2, capacity=20),
            make_room(4, type_id=3, capacity=50),
        ]
        plan = make_plan(
            1, teacher_id=1, group_id=1, audience=15, room_type_id=2, remaining=1
        )
        snapshot = make_snapshot([plan], [slot], rooms)

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [(1, slot.id, 3)])


class PlacementAccountingTests(SimpleTestCase):
    def test_placed_plus_unassigned_covers_every_lesson(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room = make_room(1)
        first = make_plan(1, teacher_id=1, group_id=1, remaining=2)
        second = make_plan(2, teacher_id=2, group_id=2, remaining=1)
        snapshot = make_snapshot([first, second], [s1, s2], [room])

        result = plan_semester(snapshot)

        self.assertEqual(len(result.placed) + len(result.unassigned), 3)
        self.assertEqual(result.unassigned, [1])
        self.assertEqual(
            [entry[0] for entry in result.placed].count(1)
            + result.unassigned.count(1),
            2,
        )
        self.assertEqual([entry[0] for entry in result.placed].count(2), 1)

    def test_successful_first_pass_places_each_lesson_once(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room_one, room_two = make_room(1), make_room(2)
        first = make_plan(1, teacher_id=1, group_id=1, remaining=1)
        second = make_plan(2, teacher_id=2, group_id=2, remaining=1)
        snapshot = make_snapshot([first, second], [s1, s2], [room_one, room_two])

        result = plan_semester(snapshot)

        self.assertEqual(len(result.placed), 2)
        self.assertEqual(result.unassigned, [])
        self.assertEqual(sorted(entry[0] for entry in result.placed), [1, 2])

    def test_deterministic_results_and_logs(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        room = make_room(1)
        plans = [
            make_plan(1, teacher_id=1, group_id=1, remaining=2),
            make_plan(2, teacher_id=2, group_id=2, remaining=1),
        ]
        first = plan_semester(make_snapshot(plans, [s1, s2], [room]))
        second = plan_semester(make_snapshot(plans, [s1, s2], [room]))

        self.assertEqual(first.placed, second.placed)
        self.assertEqual(first.unassigned, second.unassigned)
        self.assertEqual(first.logs, second.logs)

    def test_empty_slots_returns_every_lesson_unassigned(self):
        plan = make_plan(1, teacher_id=1, group_id=1, remaining=2)
        snapshot = make_snapshot([plan], [], [make_room(1)])

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [])
        self.assertEqual(result.unassigned, [1, 1])

    def test_no_schedulable_plans_returns_empty_result(self):
        plan = make_plan(1, teacher_id=1, group_id=1, remaining=0)
        snapshot = make_snapshot([plan], [], [])

        result = plan_semester(snapshot)

        self.assertEqual(result.placed, [])
        self.assertEqual(result.unassigned, [])
        self.assertEqual(result.logs, [])


class ViolationsTests(SimpleTestCase):
    def test_fits_matches_violations_on_seeded_data(self):
        import random

        rnd = random.Random(0)
        days = (MONDAY, TUESDAY)
        for case in range(200):
            slots = [
                make_slot(index + 1, day=day, period=period)
                for index, (day, period) in enumerate(
                    (day, period) for day in days for period in (1, 2)
                )
            ]
            plans = [
                make_plan(
                    plan_id,
                    teacher_id=rnd.randint(1, 3),
                    group_id=rnd.randint(1, 3),
                    stream_id=rnd.choice([None, None, 7]),
                    audience=rnd.randint(5, 40),
                    room_type_id=rnd.choice([None, 1, 2]),
                    is_exam=rnd.random() < 0.2,
                )
                for plan_id in range(1, 6)
            ]
            rooms = [
                make_room(1, type_id=1, capacity=30),
                make_room(
                    2,
                    type_id=rnd.choice((1, 2)),
                    capacity=rnd.choice((20, 40)),
                ),
            ]
            day_offs = tuple(
                DayOff(
                    rnd.choice(('teacher', 'group', 'stream')),
                    rnd.randint(1, 3),
                    (rnd.choice((1, 2, 3)),),
                )
                for _ in range(rnd.randint(0, 2))
            )
            time_blocks = tuple(
                TimeBlock(
                    rnd.choice(('teacher', 'group', 'stream')),
                    rnd.randint(1, 3),
                    ((rnd.choice((1, 2)), (rnd.choice((1, 2)),)),),
                )
                for _ in range(rnd.randint(0, 2))
            )
            max_daily = tuple(
                MaxDaily(
                    rnd.choice(('teacher', 'group', 'stream')),
                    rnd.randint(1, 3),
                    rnd.randint(1, 4),
                )
                for _ in range(rnd.randint(0, 2))
            )
            ledger = make_ledger(
                plans,
                slots,
                rooms,
                daily_limit=rnd.randint(0, 6),
                day_offs=day_offs,
                time_blocks=time_blocks,
                max_daily=max_daily,
            )
            for _ in range(rnd.randint(0, 8)):
                ledger.book(
                    rnd.choice(plans),
                    rnd.choice(slots),
                    rnd.choice((None, rooms[0], rooms[1])),
                )

            for plan in plans:
                for slot in slots:
                    for ignore in (False, True):
                        with self.subTest(
                            case=case,
                            plan=plan.id,
                            slot=slot.id,
                            ignore=ignore,
                        ):
                            self.assertEqual(
                                ledger.fits(
                                    plan,
                                    slot,
                                    ignore_daily_balance=ignore,
                                ),
                                not ledger.violations(
                                    plan,
                                    slot,
                                    ignore_daily_balance=ignore,
                                ),
                            )

    def test_daily_balance_code(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        ledger = make_ledger([plan], [slot], [], daily_limit=0)

        self.assertIn(
            'daily_balance',
            [violation.code for violation in ledger.violations(plan, slot)],
        )

    def test_teacher_busy_code(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        other = make_plan(2, teacher_id=1, group_id=2)
        ledger = make_ledger([plan, other], [slot], [])
        ledger.book(other, slot, None)

        self.assertIn(
            'teacher_busy',
            [
                violation.code
                for violation in ledger.violations(plan, slot)
            ],
        )

    def test_group_busy_code(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        other = make_plan(2, teacher_id=2, group_id=1)
        ledger = make_ledger([plan, other], [slot], [])
        ledger.book(other, slot, None)

        self.assertIn(
            'group_busy',
            [
                violation.code
                for violation in ledger.violations(plan, slot)
            ],
        )

    def test_stream_busy_code(self):
        slot = make_slot(1)
        plan = make_plan(
            1, teacher_id=1, stream_id=9, group_ids=()
        )
        other = make_plan(
            2, teacher_id=2, stream_id=9, group_ids=()
        )
        ledger = make_ledger([plan, other], [slot], [])
        ledger.book(other, slot, None)

        self.assertIn(
            'stream_busy',
            [
                violation.code
                for violation in ledger.violations(plan, slot)
            ],
        )

    def test_day_off_code(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        ledger = make_ledger(
            [plan],
            [slot],
            [],
            day_offs=(DayOff('teacher', 1, (slot.weekday,)),),
        )

        self.assertIn(
            'day_off',
            [
                violation.code
                for violation in ledger.violations(plan, slot)
            ],
        )

    def test_time_block_code(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        ledger = make_ledger(
            [plan],
            [slot],
            [],
            time_blocks=(
                TimeBlock('group', 1, ((slot.weekday, (slot.period,)),)),
            ),
        )

        self.assertIn(
            'time_block',
            [
                violation.code
                for violation in ledger.violations(plan, slot)
            ],
        )

    def test_max_daily_code(self):
        early = make_slot(1, period=1)
        late = make_slot(2, period=2)
        plan = make_plan(1, teacher_id=1, group_id=1)
        other = make_plan(2, teacher_id=1, group_id=2)
        ledger = make_ledger(
            [plan, other],
            [early, late],
            [],
            max_daily=(MaxDaily('teacher', 1, 1),),
        )
        ledger.book(other, late, None)

        self.assertIn(
            'max_daily',
            [
                violation.code
                for violation in ledger.violations(plan, early)
            ],
        )

    def test_chain_order_code(self):
        leader_slot = make_slot(1, period=1)
        target = make_slot(3, period=3)
        leader = make_plan(1, teacher_id=1, group_id=1)
        follower = make_plan(2, teacher_id=2, group_id=2)
        ledger = make_ledger(
            [leader, follower],
            [leader_slot, target],
            [],
            chains=(Chain(1, 2, 1),),
        )
        ledger.book(leader, leader_slot, None)

        self.assertIn(
            'chain_order',
            [
                violation.code
                for violation in ledger.violations(follower, target)
            ],
        )

    def test_exam_per_day_code(self):
        early = make_slot(1, period=1)
        late = make_slot(2, period=2)
        plan = make_plan(1, teacher_id=1, group_id=1, is_exam=True)
        other = make_plan(2, teacher_id=2, group_id=1, is_exam=True)
        ledger = make_ledger([plan, other], [early, late], [])
        ledger.book(other, late, None)

        self.assertIn(
            'exam_per_day',
            [
                violation.code
                for violation in ledger.violations(plan, early)
            ],
        )

    def test_room_type_code(self):
        slot = make_slot(1)
        plan = make_plan(1, group_id=1, room_type_id=1)
        room = make_room(1, type_id=2)
        ledger = make_ledger([plan], [slot], [room])

        self.assertIn(
            'room_type',
            [
                violation.code
                for violation in ledger.room_violations(plan, room, slot)
            ],
        )

    def test_room_capacity_code(self):
        slot = make_slot(1)
        plan = make_plan(1, group_id=1, audience=50)
        room = make_room(1, capacity=30)
        ledger = make_ledger([plan], [slot], [room])

        self.assertIn(
            'room_capacity',
            [
                violation.code
                for violation in ledger.room_violations(plan, room, slot)
            ],
        )

    def test_room_busy_code(self):
        slot = make_slot(1)
        plan = make_plan(1, group_id=1, audience=10)
        other = make_plan(2, group_id=2)
        room = make_room(1)
        ledger = make_ledger([plan, other], [slot], [room])
        ledger.book(other, slot, room)

        self.assertIn(
            'room_busy',
            [
                violation.code
                for violation in ledger.room_violations(plan, room, slot)
            ],
        )

    def test_room_scoped_max_daily_code(self):
        early = make_slot(1, period=1)
        late = make_slot(2, period=2)
        plan = make_plan(1, group_id=1, audience=10)
        other = make_plan(2, group_id=2)
        room = make_room(1)
        ledger = make_ledger(
            [plan, other],
            [early, late],
            [room],
            max_daily=(MaxDaily('room', 1, 1),),
        )
        ledger.book(other, early, room)

        self.assertIn(
            'max_daily',
            [
                violation.code
                for violation in ledger.room_violations(plan, room, late)
            ],
        )


class LedgerUnbookTests(SimpleTestCase):
    def test_unbook_frees_teacher(self):
        slot = make_slot(1)
        first = make_plan(1, teacher_id=7, group_id=1)
        second = make_plan(2, teacher_id=7, group_id=2)
        ledger = make_ledger([first, second], [slot], [])

        ledger.book(first, slot, None)
        self.assertFalse(ledger.fits(second, slot))

        ledger.unbook(first, slot, None)
        self.assertTrue(ledger.fits(second, slot))

    def test_unbook_frees_group(self):
        slot = make_slot(1)
        first = make_plan(1, teacher_id=1, group_id=1)
        second = make_plan(2, teacher_id=2, group_id=1)
        ledger = make_ledger([first, second], [slot], [])

        ledger.book(first, slot, None)
        self.assertFalse(ledger.fits(second, slot))

        ledger.unbook(first, slot, None)
        self.assertTrue(ledger.fits(second, slot))

    def test_unbook_frees_stream(self):
        slot = make_slot(1)
        first = make_plan(1, teacher_id=1, stream_id=10, group_ids=(1, 2))
        second = make_plan(2, teacher_id=2, stream_id=10, group_ids=(3, 4))
        ledger = make_ledger([first, second], [slot], [])

        ledger.book(first, slot, None)
        self.assertFalse(ledger.fits(second, slot))

        ledger.unbook(first, slot, None)
        self.assertTrue(ledger.fits(second, slot))

    def test_unbook_frees_room(self):
        slot = make_slot(1)
        first = make_plan(1, teacher_id=1, group_id=1)
        second = make_plan(2, teacher_id=2, group_id=2)
        room = make_room(1)
        ledger = make_ledger([first, second], [slot], [room])

        ledger.book(first, slot, room)
        self.assertFalse(ledger.room_free(room, slot))

        ledger.unbook(first, slot, room)
        self.assertTrue(ledger.room_free(room, slot))
        self.assertTrue(ledger.fits(second, slot))

    def test_unbook_frees_teacher_daily_limit(self):
        s1, s2 = make_slot(1, period=1), make_slot(2, period=2)
        first = make_plan(1, teacher_id=7, group_id=1)
        second = make_plan(2, teacher_id=7, group_id=2)
        ledger = make_ledger(
            [first, second],
            [s1, s2],
            [],
            max_daily=(MaxDaily("teacher", 7, 1),),
        )

        ledger.book(first, s1, None)
        self.assertFalse(ledger.fits(second, s2))

        ledger.unbook(first, s1, None)
        self.assertTrue(ledger.fits(second, s2))

    def test_unbook_keeps_exam_count_until_last_is_removed(self):
        s1, s2, s3 = (
            make_slot(1, period=1),
            make_slot(2, period=2),
            make_slot(3, period=3),
        )
        first = make_plan(1, teacher_id=1, group_id=1, is_exam=True)
        second = make_plan(2, teacher_id=2, group_id=1, is_exam=True)
        third = make_plan(3, teacher_id=3, group_id=1, is_exam=True)
        ledger = make_ledger([first, second, third], [s1, s2, s3], [])

        ledger.book(first, s1, None)
        ledger.book(second, s2, None)
        self.assertFalse(ledger.fits(third, s3))

        ledger.unbook(first, s1, None)
        self.assertFalse(ledger.fits(third, s3))
        self.assertIn(
            "exam_per_day",
            [violation.code for violation in ledger.violations(third, s3)],
        )

        ledger.unbook(second, s2, None)
        self.assertTrue(ledger.fits(third, s3))

    def test_latest_slot_recomputed_after_unbook(self):
        s1, s3 = make_slot(1, period=1), make_slot(3, period=3)
        plan = make_plan(1, teacher_id=1, group_id=1)
        ledger = make_ledger([plan], [s1, s3], [])

        ledger.book(plan, s1, None)
        ledger.book(plan, s3, None)
        self.assertEqual(ledger.latest_slot(plan.id), s3)

        ledger.unbook(plan, s3, None)
        self.assertEqual(ledger.latest_slot(plan.id), s1)

        ledger.unbook(plan, s1, None)
        self.assertIsNone(ledger.latest_slot(plan.id))

    def test_unbook_not_booked_raises(self):
        slot = make_slot(1)
        plan = make_plan(1, teacher_id=1, group_id=1)
        ledger = make_ledger([plan], [slot], [])

        with self.assertRaisesMessage(ValueError, "lesson is not booked"):
            ledger.unbook(plan, slot, None)


class PlacementProgressTests(SimpleTestCase):
    def _snapshot(self):
        plans = [
            make_plan(1, teacher_id=1, group_id=1, remaining=2),
            make_plan(2, teacher_id=2, group_id=2, remaining=1),
            make_plan(3, teacher_id=3, group_id=3, remaining=3),
        ]
        slots = [make_slot(i, MONDAY, i) for i in range(1, 5)]
        return make_snapshot(plans, slots, [make_room(1), make_room(2)])

    def test_progress_reports_every_lesson(self):
        calls = []
        plan_semester(self._snapshot(), lambda done, total: calls.append((done, total)))
        self.assertEqual([done for done, _ in calls], [1, 2, 3, 4, 5, 6])
        self.assertEqual({total for _, total in calls}, {6})

    def test_callback_does_not_change_result(self):
        plain = plan_semester(self._snapshot())
        with_callback = plan_semester(self._snapshot(), lambda done, total: None)
        self.assertEqual(plain.placed, with_callback.placed)
        self.assertEqual(plain.unassigned, with_callback.unassigned)
