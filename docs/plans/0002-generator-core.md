# 0002 — Schedule generator: placement core and Django adapter

| | |
|---|---|
| Status | Planned 2026-11-25. Not started. |
| Repo | `schedule_backend`, baseline `a0cea52` (`main`), branch `generator-core` (local only) |
| Source | Architecture review 2026-11-25, candidate 1 ("split the Schedule generator into a placement core + persistence adapter"). Design settled in a grilling session the same day (Q1–Q9 below). No frontend plan drives this. |
| Scope | **Local only**, like plan 0001: work and test against the local backend and `db.sqlite3`. Push to `main` deploys, so nothing is pushed or merged without the user's go-ahead. No migration. No frontend change is needed (§5). |

## 1. Goal

`ScheduleGenerator(semester_id).generate()` (`api/services/generator.py`, 499 lines) decides where lessons go, queries the DB inside its search loop and writes lessons, all in one class with two occupancy records (DB rows and `memory_schedule`) that disagree. Split it into:

- a pure **placement core**: `plan_semester(snapshot) -> PlacementResult`, with one **occupancy ledger**, testable with plain data and no DB;
- a thin **Django adapter**: builds the **snapshot** in a handful of queries, runs the core, writes the result in one transaction, raises DRF errors on failure.

The placement algorithm stays the same except for the bugs in §2. Domain terms (placement, unplaced and locked lesson, occupancy, chain, generation) are defined in `GLOSSARY.md`; snapshot and ledger are code names, defined in §4.

## 2. Findings (checked in code, 2026-11-25)

| # | Problem | Where |
|---|---|---|
| a | **Daily limits counted twice.** Each placed lesson is written to the DB (`Lesson.objects.create`) and registered in `memory_schedule`; locked lessons are in both too. `check_dynamic_constraints` and `check_room_constraints` count DB rows **plus** memory items, so `max_daily_lessons` works at about half its value. | `generator.py:128-129`, `:173-176`, `:320-331`, `:395-419` |
| b | **A locked lesson with no slot crashes generation and still commits the deletion.** A forced `sync_slots` sets `time_slot=NULL` on locked lessons whose slot is removed (`models/schedule.py:87`). `register_memory` does `slot.id` on `None`; the outer `except` turns it into `{"success": False}` and returns normally, so `@transaction.atomic` commits the delete of every unlocked lesson (`:49`). | `generator.py:44-49`, `:164-186` |
| c | **Early exits after the delete.** "No study plans found" / "No time slots found" return after unlocked lessons are already deleted. Both answer HTTP 200 `{"success": false, "error": …}`; unexpected errors answer 500 `{"error": …}`. Neither follows the `{"detail", "code"}` contract. | `generator.py:74-87`, `views/generation.py` |
| d | **Queries per slot tried.** `Room.objects.all()` per slot (`:267`), `Lesson` queries in `check_exam_day_limit` (`:439`), `check_sequential` (`:477`) and the two `max_daily_lessons` counts. | |
| e | **A follower with several leaders uses only the first chain.** `check_sequential` `break`s on the first `sequential_lessons` constraint naming the plan. Local data hits this: plan 96 follows both 104 (constraint 1) and 140 (constraint 4). | `generator.py:463-470` |
| f | **A malformed constraint fails silently.** A `sequential_lessons` config with a missing key raises `KeyError` per lesson; the per-lesson `except` makes the lesson unassigned. An unfinished chain (UI shows «плани не обрано») does the same. | `generator.py:474-475`, `:146-157` |
| g | Leftovers: `print`s (`:40`, `:223`, `:458`, view), unused `get_follower_config` and `last_date` scan (`:226-236`). | |
| h | `api/services.py` is dead: the `api/services/` package shadows it, nothing imports it, and it never sets `period_number`. | |
| — | No test touches the generator. | `api/tests/` |

Not changed (out of scope, possible follow-ups): exams are recognised by the substring «екзамен»/"exam" in the class type name; `StudyPlan.duration` is never read; constraint configs are not validated on save (review candidate 6); manual lesson moves are not conflict-checked (review candidate 5).

## 3. Decisions (grilling session, 2026-11-25)

1. **Premise (Q1).** One module decides placements from plain data with one occupancy ledger; a thin adapter loads and saves. Placement is testable without a DB.
2. **Behaviour (Q2).** Restructure and fix the confirmed bugs (a, b, d, e). Everything else stays as today: plan order (`sort_plans`: chain leaders, then followers, then streams, then plans that need a room type, then larger amounts), round-robin over plans by lesson index, first-fit over slots in `(date, period_number)` order, the daily balance limit `ceil(total_lessons / days)` with a second pass that ignores it, the least-used-room-that-day choice among rooms that fit (ascending capacity), exam detection by name, at most one exam per group per day.
3. **Unplaced locked lessons (Q3).** Left alone: still locked, still in Unassigned. They count toward their plan's amount (as slotted locked lessons do), and they occupy nothing in the ledger.
4. **Failure (Q4).** Validate and build the snapshot **before** anything is deleted. The delete of unlocked lessons and all writes happen in one transaction; any exception rolls everything back. Errors are DRF exceptions with a Ukrainian `detail` and a `code` (added by `api/exceptions.py`): missing `semester_id` → 400 `semester_required`; unknown semester → 404; no study plans → 400 `no_study_plans`; no available slots → 400 `no_time_slots`; anything else → 500 through the handler. A successful run keeps its body: `success`, `created`, `unassigned`, `logs`, `message`.
5. **Invalid constraints (Q5, Q9).** Rejected with 400 `invalid_constraint` naming the constraint (id, type, entity), before anything is deleted: unknown `type`; wrong value shape (`day_off.days` not a list of weekdays; `time_block.value` not `{"<weekday>": [periods]}`; `max_daily_lessons.value` not a positive int); `time_gap` not an int ≥ 0; a leader or follower plan id not among this semester's plans. **Unfinished chains** (leader or follower not chosen) are skipped with a warning in `logs`. Defaults the frontend relies on stay accepted: `max_daily_lessons` without `value` → 4, `time_block` without `value` → no blocks.
6. **Chains (Q8).** A follower must satisfy **every** chain it is in. `time_gap` keeps today's meaning, relative to the leader's latest lesson placed so far (now read from the ledger, not the DB): `0` = the same slot; `1` = the next period on the same day; `N ≥ 2` = any later day, or the same day with `period > leader_period + N`. A follower whose leader has no placed lesson yet cannot be placed. `_snapshot_leader`/`_snapshot_follower` keys are display labels and are ignored.
7. **Tests (Q6).** Invariant tests through `POST /api/generate-schedule/` land **before** the refactor and must pass on both sides of it. Core tests use plain snapshots, no DB. No golden-timetable comparison: fixing (a) legitimately moves lessons.
8. **Plan and branch (Q7).** This file, branch `generator-core` from `main`, local only.

## 4. Design

New package `api/services/scheduling/`:

| Module | Owns | Django? |
|---|---|---|
| `snapshot.py` | Frozen dataclasses: `PlanSpec` (id, teacher_id, group_id, stream_id, `group_ids` = the group or the stream's groups, audience size, required room type id, `remaining` = amount − locked, `is_exam`, label for logs), `SlotSpec` (id, date, period, weekday), `RoomSpec` (id, type id, capacity), typed constraints `DayOff`, `TimeBlock`, `MaxDaily(scope, entity_id, limit)`, `Chain(leader_id, follower_id, gap)`, `LockedPlacement(plan_id, slot_id \| None, room_id \| None)`, and `Snapshot` holding them. | No |
| `ledger.py` | `OccupancyLedger`: per slot the teachers, group ids and rooms taken; per date counts per teacher, group, stream and room, total day load, exam group ids; per plan its latest placed slot. `fits(plan, slot)`, `room_free(room, slot)`, `book(plan, slot, room)`. The only occupancy record. | No |
| `placement.py` | `plan_semester(snapshot) -> PlacementResult(placed: [(plan_id, slot_id, room_id)], unassigned: [plan_id], logs: [str])`. Ordering, the two passes, constraint predicates, room choice. | No |
| `django_adapter.py` | `build_snapshot(semester) -> Snapshot` (raises the §3.4/§3.5 errors), `write_result(semester, result)` (inside the caller's transaction: delete unlocked lessons, `bulk_create` placed and unassigned lessons). | Yes |
| `errors.py` | `NoStudyPlans`, `NoTimeSlots`, `InvalidConstraint` (`APIException` subclasses, like `ScheduleExists`). | DRF only |

`api/services/generator.py` keeps `ScheduleGenerator(semester_id).generate()` as the entry point (the view and its import stay): look up the semester (`get_object_or_404`), `build_snapshot`, `plan_semester`, then `write_result` in `transaction.atomic()`, and return the success body. `GenerateScheduleView` loses its `try/except` and its `{"error"}` bodies.

Locked lessons go into the snapshot, not the DB count: slotted ones are booked in the ledger before placement starts (so they count once toward limits and the day load); unplaced ones only reduce their plan's `remaining`.

## 5. Frontend impact

None required. Both callers (`admin/schedule/schedule.js:463`, `admin/semesters/semester.js:374`) go through `apiRequest`, which throws on a non-2xx status with `detail` as the message; both show that message in their error path. Their `data.success` / `data.error` checks keep working for a success body and stop firing for errors. Check both buttons by hand once (§6 phase 3).

## 6. Phases

Each phase is one commit on `generator-core` with its tests green (`.venv\Scripts\python.exe manage.py test api`).

### Phase 1 — Invariant tests on the current generator (½–1 day)
- Factories for a small semester: two groups and a stream over both, two teachers, rooms of two types and capacities, a few weeks of slots.
- HTTP tests through `POST /api/generate-schedule/`, each checking the stored lessons: no teacher, group (stream expanded) or room in two lessons of one slot; locked lessons unchanged; `day_off` and `time_block` respected; room type and capacity respected; a chain with `time_gap` 1 and 2 keeps its order; at most one exam per group per day; every plan ends with `amount` lessons (placed + unassigned + locked).
- Bugs (a)–(c), (e), (f) get tests marked `@expectedFailure`, flipped in phase 3: room `max_daily_lessons` = 2 allows 2 lessons a day; an unplaced locked lesson (after `sync_slots(force)`) does not fail generation; "no plans" deletes nothing and answers 400; a follower with two leaders follows both.
- **Done when:** the invariant tests pass on today's code.

### Phase 2 — Snapshot, ledger and placement core (1½–2 days)
- `snapshot.py`, `ledger.py`, `placement.py` as in §4, ported from the current methods with the fixes of §3.
- Core tests with hand-built snapshots, no DB: each predicate; daily limits per scope count once; unplaced locked lessons; chain gaps 0/1/N and multiple leaders; the second pass ignores only the daily balance; room choice is least used, then smallest; deterministic output for the same snapshot.
- **Done when:** core tests are green; nothing calls the core yet.

### Phase 3 — Django adapter, entry point, view (1 day)
- `django_adapter.py`, `errors.py`, the new `generate()`; delete the old methods, `print`s and the per-lesson `except`.
- Flip the `@expectedFailure` tests from phase 1; add `invalid_constraint` (400, nothing deleted) and the unfinished-chain warning.
- Query count: `assertNumQueries` bound on generation, independent of the number of slots.
- Generate on a backup copy of the local `db.sqlite3` and compare counts (placed / unassigned) before and after; click both generate buttons in the local frontend.
- **Done when:** all tests green, both buttons show the result or the Ukrainian `detail`.

### Phase 4 — Cleanup (¼ day)
- Delete `api/services.py`. Update `CLAUDE.md` (layout line for `api/services/`) and this plan's Status.

## 7. Risks

- **Behaviour change is intended**: fixing (a) and (e) changes where lessons land and may leave more lessons unassigned where limits were silently exceeded before. Phase 3 compares counts on a copy of the local DB so the change is visible, not discovered.
- **Stricter constraints**: a stored constraint that is invalid under §3.5 now blocks generation. The local DB's 6 constraints are valid (checked 2026-11-25); production is out of scope and should be checked with the same rules before it is updated.
- **Accidental deploy**: a push or merge to `main` deploys. Stay on `generator-core`.

## 8. Estimate

About 3–4½ working days.

## Revision log

| Date | Baseline | Change |
|---|---|---|
| 2026-11-25 | `a0cea52` | First draft from the architecture review (candidate 1) and grilling Q1–Q9. |
