"""Single occupancy record for the schedule placement core.

Every lesson that occupies a slot -- locked before placement starts, placed by
the core afterwards -- is recorded here exactly once.  The core asks the ledger
whether a plan fits a slot and when a room is free; nothing else keeps counts.
"""

from collections import Counter, defaultdict

from api.services.scheduling.snapshot import RoomSpec


class OccupancyLedger:
    def __init__(self, snapshot, daily_limit: int):
        self.snapshot = snapshot
        self.daily_limit = daily_limit
        self._slot_teachers = defaultdict(set)
        self._slot_groups = defaultdict(set)
        self._slot_streams = defaultdict(set)
        self._slot_rooms = defaultdict(set)
        self._day_load = defaultdict(int)
        self._day_teacher = defaultdict(Counter)
        self._day_group = defaultdict(Counter)
        self._day_stream = defaultdict(Counter)
        self._day_room = defaultdict(Counter)
        self._exam_groups = defaultdict(set)
        self._latest = {}
        self._plans = {plan.id: plan for plan in snapshot.plans}
        self._slots = {slot.id: slot for slot in snapshot.slots}
        self._slots.update({slot.id: slot for slot in snapshot.locked_slots})
        self._rooms = {room.id: room for room in snapshot.rooms}

    def book_locked(self):
        locked = []
        for placement in self.snapshot.locked:
            if placement.slot_id is None:
                continue
            slot = self._slots.get(placement.slot_id)
            plan = self._plans.get(placement.plan_id)
            if slot is None or plan is None:
                continue
            locked.append((placement, slot, plan))

        locked.sort(
            key=lambda item: (
                item[0].plan_id,
                item[1].date,
                item[1].period,
                item[0].room_id if item[0].room_id is not None else -1,
            )
        )
        for placement, slot, plan in locked:
            room = self._rooms.get(placement.room_id)
            if room is None and placement.room_id is not None:
                room = RoomSpec(id=placement.room_id, type_id=-1, capacity=0)
            self.book(plan, slot, room)

    def fits(self, plan, slot, ignore_daily_balance=False):
        if not ignore_daily_balance and self._day_load[slot.date] >= self.daily_limit:
            return False

        if plan.teacher_id in self._slot_teachers[slot.id]:
            return False

        booked_groups = self._slot_groups[slot.id]
        if any(group_id in booked_groups for group_id in plan.group_ids):
            return False

        if plan.stream_id is not None and plan.stream_id in self._slot_streams[slot.id]:
            return False

        for day_off in self.snapshot.day_offs:
            if self._matches_scope(day_off.scope, day_off.entity_id, plan):
                if slot.weekday in day_off.days:
                    return False

        for block in self.snapshot.time_blocks:
            if not self._matches_scope(block.scope, block.entity_id, plan):
                continue
            for weekday, periods in block.blocks:
                if weekday == slot.weekday and slot.period in periods:
                    return False

        for limit in self.snapshot.max_daily:
            if limit.scope == "teacher":
                if limit.entity_id == plan.teacher_id:
                    if self._day_teacher[slot.date][limit.entity_id] >= limit.limit:
                        return False
            elif limit.scope == "group":
                if limit.entity_id in plan.group_ids:
                    if self._day_group[slot.date][limit.entity_id] >= limit.limit:
                        return False
            elif limit.scope == "stream":
                if limit.entity_id == plan.stream_id:
                    if self._day_stream[slot.date][limit.entity_id] >= limit.limit:
                        return False

        for chain in self.snapshot.chains:
            if chain.follower_id != plan.id:
                continue
            leader_slot = self._latest.get(chain.leader_id)
            if leader_slot is None:
                return False
            if not self._chain_allows(leader_slot, slot, chain.gap):
                return False

        if plan.is_exam:
            if self._exam_groups[slot.date].intersection(plan.group_ids):
                return False

        return True

    def room_free(self, room, slot):
        if room.id in self._slot_rooms[slot.id]:
            return False
        for limit in self.snapshot.max_daily:
            if limit.scope == "room" and limit.entity_id == room.id:
                if self._day_room[slot.date][room.id] >= limit.limit:
                    return False
        return True

    def book(self, plan, slot, room):
        self._slot_teachers[slot.id].add(plan.teacher_id)
        self._slot_groups[slot.id].update(plan.group_ids)
        if plan.stream_id is not None:
            self._slot_streams[slot.id].add(plan.stream_id)
        if room is not None:
            self._slot_rooms[slot.id].add(room.id)

        day = slot.date
        self._day_load[day] += 1
        self._day_teacher[day][plan.teacher_id] += 1
        for group_id in plan.group_ids:
            self._day_group[day][group_id] += 1
        if plan.stream_id is not None:
            self._day_stream[day][plan.stream_id] += 1
        if room is not None:
            self._day_room[day][room.id] += 1
        if plan.is_exam:
            self._exam_groups[day].update(plan.group_ids)

        latest = self._latest.get(plan.id)
        if latest is None or (slot.date, slot.period) > (latest.date, latest.period):
            self._latest[plan.id] = slot

    def room_day_count(self, room_id: int, day) -> int:
        return self._day_room[day][room_id]

    def latest_slot(self, plan_id: int):
        return self._latest.get(plan_id)

    @staticmethod
    def _matches_scope(scope: str, entity_id: int, plan) -> bool:
        if scope == "group":
            return entity_id in plan.group_ids
        if scope == "teacher":
            return entity_id == plan.teacher_id
        if scope == "stream":
            return entity_id == plan.stream_id
        return False

    @staticmethod
    def _chain_allows(leader_slot, slot, gap: int) -> bool:
        if gap == 0:
            return slot.id == leader_slot.id
        if gap == 1:
            return slot.date == leader_slot.date and slot.period == leader_slot.period + 1
        return slot.date > leader_slot.date or (
            slot.date == leader_slot.date and slot.period > leader_slot.period + gap
        )
