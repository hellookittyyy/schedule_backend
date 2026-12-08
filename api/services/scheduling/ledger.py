"""Single occupancy record for the schedule placement core.

Every lesson that occupies a slot -- locked before placement starts, placed by
the core afterwards -- is recorded here exactly once.  The core asks the ledger
whether a plan fits a slot and when a room is free; nothing else keeps counts.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass

from api.services.scheduling.snapshot import RoomSpec

CONFLICT = "conflict"
CONSTRAINT = "constraint"


@dataclass(frozen=True)
class Violation:
    code: str
    level: str
    detail: str

    def as_dict(self):
        return {"code": self.code, "level": self.level, "detail": self.detail}


class OccupancyLedger:
    def __init__(self, snapshot, daily_limit: int):
        self.snapshot = snapshot
        self.daily_limit = daily_limit
        self._slot_teachers = defaultdict(dict)
        self._slot_groups = defaultdict(dict)
        self._slot_streams = defaultdict(dict)
        self._slot_rooms = defaultdict(dict)
        self._day_load = defaultdict(int)
        self._day_teacher = defaultdict(Counter)
        self._day_group = defaultdict(Counter)
        self._day_stream = defaultdict(Counter)
        self._day_room = defaultdict(Counter)
        self._exam_groups = defaultdict(Counter)
        self._latest = {}
        self._plan_slots = defaultdict(list)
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
        return not self.violations(
            plan,
            slot,
            ignore_daily_balance=ignore_daily_balance,
            first_only=True,
        )

    def violations(
        self,
        plan,
        slot,
        *,
        ignore_daily_balance=False,
        chain_any=False,
        first_only=False,
    ):
        found = []

        def add(code, level, detail):
            found.append(Violation(code=code, level=level, detail=detail))
            return first_only

        if not ignore_daily_balance and self._day_load[slot.date] >= self.daily_limit:
            if add("daily_balance", CONSTRAINT, "Перевищено денний баланс генерації"):
                return found

        teacher_plan_id = self._slot_teachers[slot.id].get(plan.teacher_id)
        if teacher_plan_id is not None:
            detail = f"Викладач у цей час уже веде: {self._label(teacher_plan_id)}"
            if add("teacher_busy", CONFLICT, detail):
                return found

        booked_groups = self._slot_groups[slot.id]
        for group_id in plan.group_ids:
            group_plan_id = booked_groups.get(group_id)
            if group_plan_id is not None:
                detail = f"Група в цей час уже має заняття: {self._label(group_plan_id)}"
                if add("group_busy", CONFLICT, detail):
                    return found
                break

        if plan.stream_id is not None:
            stream_plan_id = self._slot_streams[slot.id].get(plan.stream_id)
            if stream_plan_id is not None:
                detail = f"Потік у цей час уже має заняття: {self._label(stream_plan_id)}"
                if add("stream_busy", CONFLICT, detail):
                    return found

        for day_off in self.snapshot.day_offs:
            if self._matches_scope(day_off.scope, day_off.entity_id, plan):
                if slot.weekday in day_off.days:
                    if add("day_off", CONSTRAINT, "Вихідний день за обмеженням семестру"):
                        return found
                    break

        for block in self.snapshot.time_blocks:
            if not self._matches_scope(block.scope, block.entity_id, plan):
                continue
            for weekday, periods in block.blocks:
                if weekday == slot.weekday and slot.period in periods:
                    if add("time_block", CONSTRAINT, "Заборонений час за обмеженням семестру"):
                        return found
                    break
            else:
                continue
            break

        for limit in self.snapshot.max_daily:
            if limit.scope == "teacher":
                if limit.entity_id == plan.teacher_id:
                    if self._day_teacher[slot.date][limit.entity_id] >= limit.limit:
                        if add("max_daily", CONSTRAINT, f"Досягнуто ліміт {limit.limit} занять на день"):
                            return found
                        break
            elif limit.scope == "group":
                if limit.entity_id in plan.group_ids:
                    if self._day_group[slot.date][limit.entity_id] >= limit.limit:
                        if add("max_daily", CONSTRAINT, f"Досягнуто ліміт {limit.limit} занять на день"):
                            return found
                        break
            elif limit.scope == "stream":
                if limit.entity_id == plan.stream_id:
                    if self._day_stream[slot.date][limit.entity_id] >= limit.limit:
                        if add("max_daily", CONSTRAINT, f"Досягнуто ліміт {limit.limit} занять на день"):
                            return found
                        break

        for chain in self.snapshot.chains:
            if chain.follower_id != plan.id:
                continue
            if chain_any:
                leader_slots = self._plan_slots.get(chain.leader_id) or []
                allowed = any(
                    self._chain_allows(leader_slot, slot, chain.gap)
                    for leader_slot in leader_slots
                )
                leader_booked = bool(leader_slots)
            else:
                leader_slot = self._latest.get(chain.leader_id)
                leader_booked = leader_slot is not None
                allowed = leader_booked and self._chain_allows(leader_slot, slot, chain.gap)
            if not allowed:
                leader_label = self._label(chain.leader_id)
                if leader_booked:
                    detail = f"Порушено порядок: заняття має йти після «{leader_label}»"
                else:
                    detail = f"Спершу треба розмістити «{leader_label}»"
                if add("chain_order", CONSTRAINT, detail):
                    return found
                break

        if plan.is_exam:
            if any(self._exam_groups[slot.date][g] > 0 for g in plan.group_ids):
                if add("exam_per_day", CONSTRAINT, "У групи вже є екзамен цього дня"):
                    return found

        return found

    def room_violations(self, plan, room, slot):
        found = []
        if plan.room_type_id is not None and room.type_id != plan.room_type_id:
            found.append(
                Violation(
                    code="room_type",
                    level=CONFLICT,
                    detail="Аудиторія не відповідає потрібному типу",
                )
            )
        if room.capacity < plan.audience:
            found.append(
                Violation(
                    code="room_capacity",
                    level=CONFLICT,
                    detail=(
                        f"Аудиторія замала: {room.capacity} місць"
                        f" на {plan.audience} студентів"
                    ),
                )
            )
        found.extend(self._room_occupancy_violations(room, slot))
        return found

    def _room_occupancy_violations(self, room, slot):
        found = []
        room_plan_id = self._slot_rooms[slot.id].get(room.id)
        if room_plan_id is not None:
            found.append(
                Violation(
                    code="room_busy",
                    level=CONFLICT,
                    detail=f"Аудиторія в цей час зайнята: {self._label(room_plan_id)}",
                )
            )
        for limit in self.snapshot.max_daily:
            if limit.scope == "room" and limit.entity_id == room.id:
                if self._day_room[slot.date][room.id] >= limit.limit:
                    found.append(
                        Violation(
                            code="max_daily",
                            level=CONSTRAINT,
                            detail=f"Досягнуто ліміт {limit.limit} занять на день",
                        )
                    )
                    break
        return found

    def room_free(self, room, slot):
        return not self._room_occupancy_violations(room, slot)

    def book(self, plan, slot, room):
        self._slot_teachers[slot.id][plan.teacher_id] = plan.id
        for group_id in plan.group_ids:
            self._slot_groups[slot.id][group_id] = plan.id
        if plan.stream_id is not None:
            self._slot_streams[slot.id][plan.stream_id] = plan.id
        if room is not None:
            self._slot_rooms[slot.id][room.id] = plan.id
        self._plan_slots[plan.id].append(slot)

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

    def unbook(self, plan, slot, room):
        plan_slots = self._plan_slots.get(plan.id, [])
        for index, booked_slot in enumerate(plan_slots):
            if booked_slot.id == slot.id:
                break
        else:
            raise ValueError("lesson is not booked")

        if self._slot_teachers[slot.id].get(plan.teacher_id) == plan.id:
            del self._slot_teachers[slot.id][plan.teacher_id]
        for group_id in plan.group_ids:
            if self._slot_groups[slot.id].get(group_id) == plan.id:
                del self._slot_groups[slot.id][group_id]
        if plan.stream_id is not None:
            if self._slot_streams[slot.id].get(plan.stream_id) == plan.id:
                del self._slot_streams[slot.id][plan.stream_id]
        if room is not None:
            if self._slot_rooms[slot.id].get(room.id) == plan.id:
                del self._slot_rooms[slot.id][room.id]

        del plan_slots[index]

        day = slot.date
        self._day_load[day] -= 1
        self._day_teacher[day][plan.teacher_id] -= 1
        for group_id in plan.group_ids:
            self._day_group[day][group_id] -= 1
        if plan.stream_id is not None:
            self._day_stream[day][plan.stream_id] -= 1
        if room is not None:
            self._day_room[day][room.id] -= 1
        if plan.is_exam:
            self._exam_groups[day].subtract(plan.group_ids)

        if plan_slots:
            self._latest[plan.id] = max(
                plan_slots, key=lambda booked: (booked.date, booked.period)
            )
        else:
            self._latest.pop(plan.id, None)

    def room_day_count(self, room_id: int, day) -> int:
        return self._day_room[day][room_id]

    def latest_slot(self, plan_id: int):
        return self._latest.get(plan_id)

    def _label(self, plan_id: int) -> str:
        plan = self._plans.get(plan_id)
        if plan is None:
            return "інше заняття"
        return plan.label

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
