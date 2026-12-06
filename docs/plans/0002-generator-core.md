# 0002 — Schedule generator: placement core and Django adapter

| | |
|---|---|
| Status | Phases 1–4 done on branch `generator-core` (2026-11-25), local only. Phase-3 local-DB steps done; only the two generate buttons remain to be clicked by hand in the local frontend (the HTTP responses were checked). |
| Repo | `schedule_backend`, baseline `93f3205` (code identical to `main` at `a0cea52`), branch `generator-core` (local only) |
| Source | Architecture review 2026-11-25, candidate 1 ("split the Schedule generator into a placement core + persistence adapter"). Design settled in a grilling session the same day (Q1–Q9 below), then a plan review (rulings A–C). No frontend plan drives this. |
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
| b | **A locked lesson with no slot crashes generation and still commits the deletion.** A forced `sync_slots` sets `time_slot=NULL` on locked lessons whose slot is removed (`models/schedule.py:87`). `register_memory` does `slot.id` on `None` (`:183`); the outer `except` (`:164`) turns it into `{"success": False}` and returns normally, so `@transaction.atomic` commits the delete of every unlocked lesson (`:49`). | `generator.py:44-49`, `:164-191` |
| c | **Early exits after the delete.** "No study plans found" (also returned when every plan is fully covered by locked lessons, `:71-75`) and "No time slots found" return after unlocked lessons are already deleted. Both answer HTTP 200 `{"success": false, "error": …}`; unexpected errors answer 500 `{"error": …}`. Neither follows the `{"detail", "code"}` contract. | `generator.py:71-87`, `views/generation.py:10-27` |
| d | **Queries per slot tried.** `Room.objects.all()` per slot (`:267`), `Lesson` queries in `check_exam_day_limit` (`:439`), `check_sequential` (`:477`) and the two `max_daily_lessons` counts (`:320`, `:395`). | |
| e | **A follower with several leaders uses only the first chain.** `check_sequential` `break`s on the first `sequential_lessons` constraint naming the plan. Local data does not show this (see §7); phase 1 builds the case. | `generator.py:463-470` |
| f | **A malformed constraint fails silently.** A `sequential_lessons` config with a missing key raises `KeyError` per lesson (`:474-475`, also `cfg["value"]` at `:262`); the per-lesson `except` makes the lesson unassigned. An unfinished chain (UI shows «плани не обрано») leaves the follower unassigned too (no leader lesson → `False`, `:483-484`). | `generator.py:140-151` |
| g | Leftovers: `print`s (`:40`, `:223`, `:458`, `views/generation.py:23`), the unused `get_follower_config` result and `last_date` scan (`:226-236`). | |
| h | `api/services.py` is dead: the `api/services/` package shadows it, nothing imports it, and it never sets `period_number`. | |
| — | No test touches the generator. | `api/tests/` |

Not changed (out of scope, possible follow-ups): exams are recognised by the substring «екзамен»/"exam" in the class type name; `StudyPlan.duration` is never read; constraint configs are not validated on save (review candidate 6); manual lesson moves are not conflict-checked (review candidate 5); the constraint editor keeps a chain's plan ids when its semester is changed (`schedule_frontend/admin/constraints/constraint.js:268-273`), which is how constraint 1 below became cross-semester.

## 3. Decisions (grilling session and plan review, 2026-11-25)

1. **Premise (Q1).** One module decides placements from plain data with one occupancy ledger; a thin adapter loads and saves. Placement is testable without a DB.
2. **Behaviour (Q2).** Restructure and fix the confirmed bugs (a, b, d, e). Everything else stays as today: plan order (`sort_plans`: chain leaders, then followers, then streams, then plans that need a room type, then larger amounts), round-robin over plans by lesson index, first-fit over slots in `(date, period_number)` order, the daily balance limit `ceil(total_lessons / days)` with a second pass that ignores it, the least-used-room-that-day choice among rooms that fit (ascending capacity, ties by room id), exam detection by name, at most one exam per group per day. Constraint scope also stays as today (`generator.py:356-359`, `:388-392`):
   - a group constraint applies to the group's plans and to plans of streams containing it; its daily maximum counts both;
   - a stream constraint applies only to that stream's own plans and counts only their lessons;
   - a teacher or room constraint applies to that teacher's plans or that room.
3. **Unplaced locked lessons (Q3).** Left alone: still locked, still in Unassigned. They count toward their plan's amount (as slotted locked lessons do), and they occupy nothing in the ledger.
4. **Failure (Q4, rulings A and C).** Validate and build the snapshot **before** anything is deleted. The delete of unlocked lessons and all writes happen in one transaction; any exception rolls everything back. Errors are DRF exceptions with a Ukrainian `detail` and a `code` (added by `api/exceptions.py`):
   - missing or non-integer `semester_id` → 400 `semester_required`;
   - unknown semester → 404 `not_found`, `detail` «Семестр не знайдено» (raise `NotFound`, not `get_object_or_404`, whose message is English);
   - the semester has no study plans at all → 400 `no_study_plans`;
   - no available slots → 400 `no_time_slots`;
   - anything else → 500 `generation_failed` with a Ukrainian `detail` (ruling A). `generate()` catches unexpected exceptions **outside** the transaction (so it has already rolled back), logs the traceback, and re-raises them as this `APIException`. The global handler is not changed: it returns `None` for non-DRF exceptions (`api/exceptions.py:68-71`), which would make Django answer with an HTML page that the frontend reads as a broken route (`schedule_frontend/assets/js/api.js:25-31`).

   A semester whose plans are all fully covered by locked lessons is **not** an error (ruling C): it deletes the unlocked leftovers and answers success with `created: 0`. A successful run keeps its body: `success`, `created`, `unassigned`, `logs`, `message`.
5. **Invalid constraints (Q5, Q9, ruling B).** Only **active** constraints (`is_active=True`) are validated and used. An invalid one is rejected with 400 `invalid_constraint` naming the constraint (id, type, entity), before anything is deleted:
   - unknown `type`;
   - wrong value shape: `day_off.days` not a list of weekdays; `time_block.value` not `{"<weekday>": [periods]}` (an empty period list is valid); `max_daily_lessons.value` not a positive int;
   - `time_gap` not an int ≥ 0;
   - a leader or follower plan id not among this semester's plans (all its plans, including fully locked ones). This stays a 400 (ruling B, keeping Q5): local constraint 1 must be fixed before phase 3 (§6).

   **Unfinished chains** (leader or follower not chosen) are skipped with a warning in `logs`. Defaults the frontend relies on stay accepted: `max_daily_lessons` without `value` → 4, `time_block` without `value` → no blocks.
6. **Chains (Q8).** A follower must satisfy **every** chain it is in. `time_gap` keeps today's meaning, relative to the leader's latest lesson so far, meaning the leader lesson with the greatest `(date, period)` among its locked and already placed lessons (today `generator.py:477-481`; now read from the ledger, not the DB):
   - `0` = the same slot;
   - `1` = the next period on the same day;
   - `N ≥ 2` = any later day, or the same day with `period > leader_period + N`.

   A follower whose leader has no lesson in the ledger yet cannot be placed. `_snapshot_leader`/`_snapshot_follower` keys are display labels and are ignored.
7. **Tests (Q6).** Invariant tests through `POST /api/generate-schedule/` land **before** the refactor and must pass on both sides of it. Core tests use plain snapshots, no DB. No golden-timetable comparison: fixing (a) legitimately moves lessons.
8. **Plan and branch (Q7).** This file, branch `generator-core` from `main`, local only.

## 4. Design

New package `api/services/scheduling/`:

| Module | Owns | Django? |
|---|---|---|
| `snapshot.py` | Frozen dataclasses: `PlanSpec` (id, teacher_id, group_id, stream_id, `group_ids` = the group or the stream's groups, audience size, required room type id, `remaining` = amount − locked, `is_exam`, label for logs), `SlotSpec` (id, date, period, weekday), `RoomSpec` (id, type id, capacity), typed constraints `DayOff`, `TimeBlock`, `MaxDaily(scope, entity_id, limit)`, `Chain(leader_id, follower_id, gap)`, `LockedPlacement(plan_id, slot_id \| None, room_id \| None)`, and `Snapshot` holding them. `Snapshot.slots` holds the available slots in `(date, period)` order; the slots of locked lessons that are not available are held separately, for booking only. `Snapshot.rooms` is ordered by `(capacity, id)`. | No |
| `ledger.py` | `OccupancyLedger`: per slot the teachers, group ids and rooms taken; per date counts per teacher, group, stream and room (scoped as in §3.2), total day load, exam group ids; per plan its latest slot by `(date, period)`. `fits(plan, slot)`, `room_free(room, slot)`, `book(plan, slot, room)`. The only occupancy record. | No |
| `placement.py` | `plan_semester(snapshot) -> PlacementResult(placed: [(plan_id, slot_id, room_id)], unassigned: [plan_id], logs: [str])`. Ordering, the two passes, constraint predicates, room choice. | No |
| `django_adapter.py` | `build_snapshot(semester) -> Snapshot` (raises the §3.4/§3.5 errors), `write_result(semester, result)` (inside the caller's transaction: delete unlocked lessons, `bulk_create` placed and unassigned lessons). | Yes |
| `errors.py` | `NoStudyPlans`, `NoTimeSlots`, `InvalidConstraint`, `GenerationFailed` (`APIException` subclasses, like `ScheduleExists` in `api/exceptions.py:74`). | DRF only |

`api/services/generator.py` keeps `ScheduleGenerator(semester_id).generate()` as the entry point (the view and its import stay):
1. Check `semester_id` and look up the semester (§3.4).
2. Run `build_snapshot` and `plan_semester`.
3. Run `write_result` in `transaction.atomic()`.
4. Return the success body.

Any non-DRF exception from steps 2–3 is logged and re-raised as `GenerationFailed`. `GenerateScheduleView` loses its `try/except` and its `{"error"}` bodies.

Locked lessons go into the snapshot, not the DB count: slotted ones (including those on unavailable slots) are booked in the ledger before placement starts, so they count once toward limits and the day load. Unplaced ones only reduce their plan's `remaining`.

## 5. Frontend impact

None required. Both callers (`admin/schedule/schedule.js:463`, `admin/semesters/semester.js:374`) go through `apiRequest`, which throws on a non-2xx status with `detail` as the message (`assets/js/api.js:48-52`); both show that message in their error path. Their `data.success` / `data.error` checks keep working for a success body and stop firing for errors. Check both buttons by hand once (§6 phase 3).

## 6. Phases

Each phase is one commit on `generator-core` with its tests green (`.venv\Scripts\python.exe manage.py test api`).

### Phase 1 — Invariant tests on the current generator (½–1 day)
- Factories in `api/tests/factories.py`: time slots (via `Semester.synchronize_slots()`) and `make_constraint`. Build a small semester with two groups, a stream over both, two teachers, rooms of two types and capacities, and a few weeks of slots.
- HTTP tests through `POST /api/generate-schedule/`. Each checks the stored lessons for:
  - no teacher, group (stream expanded) or room in two lessons of one slot;
  - locked lessons unchanged;
  - `day_off` and `time_block` respected;
  - room type and capacity respected;
  - a chain with `time_gap` 1 and 2 keeps its order;
  - at most one exam per group per day;
  - every plan ends with `amount` lessons (placed + unassigned + locked).
- Bugs (a)–(c), (e) and (f) get tests marked `@expectedFailure`, flipped in phase 3:
  - (a) a room `max_daily_lessons` of 2 allows 2 lessons a day;
  - (b) an unplaced locked lesson (after `synchronize_slots(force_delete=True)`) does not fail generation;
  - (c) with unlocked lessons and no available slots, generation deletes nothing and answers 400; a semester with no plans answers 400;
  - (e) a follower with two leaders in the same semester follows both;
  - (f) a chain missing `time_gap` answers 400 and deletes nothing.
- **Done when:** the invariant tests pass on today's code.

### Phase 2 — Snapshot, ledger and placement core (1½–2 days)
- `snapshot.py`, `ledger.py`, `placement.py` as in §4, ported from the current methods with the fixes of §3.
- Core tests with hand-built snapshots, no DB:
  - each predicate;
  - daily limits per scope count once, with the §3.2 scopes;
  - unplaced locked lessons, and locked lessons on unavailable slots;
  - chain gaps 0/1/N and multiple leaders;
  - the second pass ignores only the daily balance;
  - room choice is least used, then smallest, then lowest id;
  - deterministic output for the same snapshot.
- **Done when:** core tests are green; nothing calls the core yet.

### Phase 3 — Django adapter, entry point, view (1 day)
- `django_adapter.py`, `errors.py`, the new `generate()`; delete the old methods, `print`s and the per-lesson `except`.
- Flip the `@expectedFailure` tests from phase 1. Add tests for:
  - `invalid_constraint` (400, nothing deleted), including a chain naming another semester's plan and an inactive invalid constraint that is ignored;
  - the unfinished-chain warning;
  - a fully locked semester (success, `created: 0`);
  - non-integer and unknown `semester_id`;
  - an unexpected exception → 500 JSON `generation_failed`, nothing deleted.
- Query count: `assertNumQueries` bound on generation, independent of the number of slots.
- Fix local data first: back up `db.sqlite3` (`db.sqlite3.bak-<date>-constraint1`), then delete or repoint constraint 1 (semester 4, chain 104 → 96, both plans in semester 1).
- Compare counts before and after. The DB path is fixed in `config/settings.py:65-70`, so:
  1. Back up `db.sqlite3` as `db.sqlite3.bak-<date>-gen-compare`.
  2. On the phase-2 commit (old generator), generate semesters 1 and 4 and record placed / unassigned.
  3. Restore the backup.
  4. On phase 3, generate both again and record the counts.
  5. Restore the backup again.
- Click both generate buttons in the local frontend.
- **Done when:** all tests green, counts recorded in the revision log, both buttons show the result or the Ukrainian `detail`.

### Phase 4 — Cleanup (¼ day)
- Delete `api/services.py`. Update `CLAUDE.md` (layout line for `api/services/`: generator entry point plus `scheduling/` core) and this plan's Status.

## 7. Risks

- **Behaviour change is intended**: fixing (a) and (e) changes where lessons land and may leave more lessons unassigned where limits were silently exceeded before. Phase 3 compares counts on the local DB so the change is visible, not discovered.
- **Stricter constraints**: a stored active constraint that is invalid under §3.5 now blocks generation. Local DB, checked 2026-11-25: of 6 constraints, constraint 1 (semester 4) names plans 104 and 96 from semester 1 and would block semester 4; the other 5 are valid. Constraints 1 and 4 both have follower 96 but sit in different semesters, so local data does not exercise (e). Production is out of scope and should be checked with the same rules before it is updated. The frontend can create such records (§2 "Not changed").
- **Accidental deploy**: a push or merge to `main` deploys. Stay on `generator-core`.

## 8. Estimate

About 3–4½ working days.

## Revision log

| Date | Baseline | Change |
|---|---|---|
| 2026-11-25 | `a0cea52` | First draft from the architecture review (candidate 1) and grilling Q1–Q9. |
| 2026-11-25 | `93f3205` | Plan review. Rulings: A = JSON 500 `generation_failed` raised by the generator, the handler is unchanged; B = cross-semester chain stays a 400, fix local constraint 1 first; C = a fully locked semester is success with `created: 0`. Fixed: the "local data hits (e)" and "constraints valid" claims; the line references for (b), (c), (f); a test for (f); the no-plans test moved to the no-slots case; `semester_id` checks; locked lessons on unavailable slots; only active constraints are validated; the three "as today" details (latest leader lesson, room tie-break, constraint scope); the compare procedure; factories. |
| 2026-11-25 | `a6dcd6b` | Phases 1–4 implemented on `generator-core`; phase-3 local-DB comparison and frontend button checks pending verification. |
| 2026-11-25 | `9cd7837` | Verification. Local constraint 1 deactivated (`is_active=False`, backup `db.sqlite3.bak-2026-11-25-constraint1`). Counts on `db.sqlite3.bak-2026-11-25-gen-compare`, placed / unassigned: semester 1 old 170 / 124 → new 175 / 119 (fix a); semester 4 old 959 / 96 → new 959 / 96. HTTP: `semester_id` 1 → 200 success; `"abc"` and missing → 400 `semester_required`; 9999 → 404 `not_found`; all JSON. DB restored after each run. |
