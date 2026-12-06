# 0004 — P1: semester calendar rules, constraint validation on save, demo dataset

| | |
|---|---|
| Status | Phases 1–3 implemented on p1-fixes, not deployed. |
| Repo | `schedule_backend`. Baseline `26698bc` (branch `p0-fixes`, plan 0003 done, not deployed). New branch `p1-fixes`: from `main` if plan 0003 is deployed first (§6 phase 0), otherwise from `p0-fixes`. |
| Source | Coursework roadmap 2026-12-06, P1 items 2, 3 and 5 (item 1 is plan 0003 §7, item 4 is frontend only). The frontend half is [`schedule_frontend/docs/plans/0004-p1-calendar-constraints-banner.md`](../../../schedule_frontend/docs/plans/0004-p1-calendar-constraints-banner.md). |
| Scope | **Local only** until the user's go-ahead. No model change, no migration. Contract changes are additive except that invalid semester configs and invalid constraints, accepted today, become 400. |

## 1. Goal

- **A. The semester calendar does what the form and last year's paper promise.** Holidays (`dates_excluded`), extra working days (`dates_included`), and blocked periods (`day_time_excluded`, `date_time_excluded`) shape the time slots.
- **B. A broken constraint is refused when it is saved**, not when someone presses «Згенерувати».
- **C. A reproducible demo dataset** with no feasibility blockers, for the defence demo and for the optimiser experiment that comes next.

## 2. Findings (checked in code and on the local DB, 2026-12-06)

### A. Semester calendar

| # | Finding | Where |
|---|---|---|
| A1 | `synchronize_slots()` reads only `time_schedule` and `weekends`. `dates_excluded`, `dates_included`, `day_time_excluded` and `date_time_excluded` are stored but never read. A holiday entered in the form still gets six slots. | `api/models/schedule.py`, `Semester.synchronize_slots` |
| A2 | The form edits `dates_excluded` and `dates_included` as free text, one date per line, with no check; it always sends `day_time_excluded: {}` and `date_time_excluded: {}` (no editor exists). | `schedule_frontend/admin/semesters/semester.js:428-456` |
| A3 | The calendar step lists «Виключені дати» and «Додаткові робочі дати» as if they were in effect. | `schedule_frontend/admin/semesters/calendar.js:167-171` |
| A4 | `SemesterSerializer.update` decides on a re-sync from `(start_date, end_date, time_schedule, weekends)` only, so changing the other four keys would not rebuild slots even once A1 is fixed. | `api/serializers/schedule.py:69-104` |
| A5 | Nothing validates the config: an unknown weekday name, a malformed date, a date outside the semester, or `time_schedule` rows with `end <= start` are saved as-is. | same |
| A6 | `update_or_create` forces `is_available=True` on every slot it touches. | `synchronize_slots` |

Both local semesters store all six keys with empty values, so fixing A1 changes no existing slots.

Not a bug, correcting the roadmap: the pre-check in `sync_slots` and the delete in `synchronize_slots` both use `study_plan__semester` (it also catches unplaced lessons, which have no slot). Plan 0001 (g) is resolved; nothing to do.

### B. Constraints

| # | Finding | Where |
|---|---|---|
| B1 | `SemesterConstraintSerializer.validate` checks only «exactly one entity, or none for a chain». The config (type, days, periods, limit, chain plan ids, gap) is checked only by `_parse_constraints` at generation, which then refuses the **whole** generation with `invalid_constraint`. | `api/serializers/schedule.py:142-167`, `api/services/scheduling/django_adapter.py:153-250` |
| B2 | A chain can name plans of another semester. The editor keeps `leader_plan_id`/`follower_plan_id` when the constraint's semester is changed. Local constraint 1 (semester 4, plans of semester 1) is such a record; it is inactive since plan 0002. | `schedule_frontend/admin/constraints/constraint.js:268-273` |
| B3 | An unfinished chain (no plans chosen yet) is legitimate: the editor's Draft saves it while the user picks plans, and generation skips it with a warning. Validation must keep allowing it. | `django_adapter.py` (`warnings`), plan 0003 frontend Draft lifecycle |
| B4 | `SemesterConstraint.clean()` repeats the entity rule; Django admin is the only caller. | `api/models/schedule.py` |

### C. Data

| Semester | `feasibility` today | Why |
|---|---|---|
| 1 «… Екзаменаційна сесія» (12 days, 72 slots) | 2 × `teacher_overload` (№9: 80 > 72, №14: 160 > 72), `room_type_overload` (type 1: 166 > 144) | A two-week exam session holding a full term of lectures and labs. |
| 4 «2 семестр 2025/2026» | none | The room problem of plan 0003 §2.C is gone (7 rooms now). |

- `populate_db` cannot rebuild data: it hard-codes semester id 6 and room/class-type ids 1–3, and asks `input()` (`api/management/commands/populate_db.py:15-40`). `populate_exams` is similar.
- Production has its own data (3 semesters, 168 plans, plan 0003 §7) that this plan does not touch.

## 3. Decisions

Marked (confirmed 2026-12-06: default kept) where the user should rule; the default is what the plan implements.

1. **Calendar config format** (keys already stored, values defined now):
   - `dates_excluded`: list of `YYYY-MM-DD` inside the semester → those dates get **no** slots.
   - `dates_included`: list of `YYYY-MM-DD` inside the semester → those dates get slots even on a weekend day. A slot on such a day keeps its real weekday; per-weekday constraints of that weekday apply. (confirmed 2026-12-06: default kept) «Відпрацювання за розкладом понеділка» (a Saturday that follows Monday's timetable) is not modelled.
   - `day_time_excluded`: `{"Monday": [4], ...}` (weekday names as in `weekends`, periods 1-based) → those slots are created with `is_available=False` on every such weekday. Example: a curator hour.
   - `date_time_excluded`: `{"2026-03-09": [3, 4], ...}` → the same for one date.
   - A date in both lists, an unknown weekday, a period outside `1..len(time_schedule)`, a date outside the semester, a malformed date, or a `time_schedule` row with `end <= start` → **400** `invalid_calendar` with `errors: [{field, detail}]` in Ukrainian.
2. **Blocked periods are kept as unavailable slots**, not deleted, so the calendar can show them and a later un-block keeps slot ids. The generator and the move rules already ignore `is_available=False` slots (`build_snapshot` filters them; plan 0003 `slot_unavailable`).
3. **Re-sync rule stays as plan 0001 §3.3**, with the slot inputs extended to all six keys: a change to any of them with an existing schedule → 409 `schedule_exists` unless confirmed, and a confirmed re-sync deletes all lessons of the semester. (confirmed 2026-12-06: default kept) A finer rule (adding a holiday removes only that day's lessons) is possible but out of scope.
4. **One constraint parser.** `_parse_constraints` is split so that one constraint can be parsed alone: `parse_constraint(constraint, plan_ids) -> ParsedConstraint | Warning`, raising `InvalidConstraint`. The serializer calls it with the plan ids of the constraint's **target** semester; the adapter keeps calling it for every active constraint. Same messages at save time and at generation.
5. **Validation runs for active and inactive constraints alike**, since activating must not be the moment a record turns out invalid. An unfinished chain (B3) passes.
6. **Existing invalid records are not migrated.** A read-only management command `check_constraints` lists them (local: constraint 1); the user fixes or deletes them. Generation keeps refusing them as today.
7. **Demo data: a new command `seed_demo`**, not a repair of `populate_db`:
   - non-interactive, deterministic (`--seed`), sizes `--size small|medium|large` (≈ 6 / 15 / 30 groups);
   - creates its own semester «Демо …» with a full term (16 weeks, 6 periods, Sunday off, two holidays and one extra working day so A is visible), its own groups, streams, teachers, subjects, room types and rooms, all names prefixed «Демо», and plans sized from a curriculum template (lectures to streams, practicals and labs to groups);
   - `--reset` deletes only what an earlier `seed_demo` created (by the prefix), never other data;
   - ends by running `feasibility.check` and **fails** if there is any `block` issue, so the data is feasible by construction.
   `populate_db` and `populate_exams` stay untouched, marked legacy in `CLAUDE.md`. (confirmed 2026-12-06: default kept) Deleting them instead.
8. **Local semester 1 is kept as is**, as a ready negative example for the demo of the feasibility blockers.

## 4. Design

### 4.1 Calendar (phase 1)

- `api/services/calendar.py` (Django-free): `validate_config(config, start, end) -> list[FieldError]` and `plan_slots(config, start, end) -> list[(date, period, start_time, end_time, is_available)]`. Pure, unit-tested.
- `Semester.synchronize_slots` builds from `plan_slots`: `update_or_create` with `is_available` from the plan (A6), stale-slot handling unchanged.
- `SemesterSerializer`: `validate_generation_config` calls `validate_config` (dates from the payload or the instance) → 400 `invalid_calendar`; `_slot_inputs` includes the four new keys, normalised (sorted lists, sorted dict items) so a reordering is not a change.
- Also validated on `POST /semesters/` (create) and on `sync_slots`.

### 4.2 Constraints (phase 2)

- `django_adapter.parse_constraint` extracted from `_parse_constraints` (behaviour identical; plan 0002/0003 tests guard it).
- `SemesterConstraintSerializer.validate`: after the entity rule, build `plan_ids` of `data['semester']` (or the instance's) and call `parse_constraint`; `InvalidConstraint` → 400 with the same `detail` and `code: invalid_constraint`.
- `check_constraints` command: prints `id, semester, type, reason` for every record that fails; exit code 1 if any.

### 4.3 Demo data (phase 3)

- `api/management/commands/seed_demo.py` + a small curriculum table in `api/management/demo_curriculum.py` (subjects per course, hours per class type, room type per class type).
- Room sizing: for each room type, capacity ≥ the largest audience that needs it, and enough rooms for the weekly load with ≥ 20 % slack; teacher load ≤ 70 % of slots. The final `feasibility.check` is the guard, not these rules.

## 5. Frontend impact

Frontend plan 0004: calendar fields editor and 400 field errors (A), clearing chain plans on semester change and showing the save-time 400 (B), and the B-7 banner layout. No other contract change.

## 6. Phases

### Phase 0 — Base (¼ day, needs the user's go-ahead for the deploy)

- Preferred: deploy plan 0003 by its runbook (§7 there), then branch `p1-fixes` from the new `main`. Otherwise branch from `p0-fixes` and merge into `main` after 0003.
- Back up `db.sqlite3` (`…bak-<date>-pre-plan0004`), tests green, record the count.

### Phase 1 — Calendar rules (1–1½ days)

- §4.1. Tests: pure tests for every rule of decision 1 and every error; serializer tests (create with holidays → no slots that date; blocked periods → `is_available=False`; change of any new key with lessons → 409, with confirm → re-sync; reorder only → no re-sync; invalid → 400 `invalid_calendar` with `errors`).
- **Done when:** on a copy of the local DB, adding `2026-03-09` to `dates_excluded` of semester 4 (after confirm) leaves that date with no slots, and `{"Thursday": [4]}` makes every Thursday period 4 unavailable; generation skips both.

### Phase 2 — Constraint validation (1 day)

- §4.2. Tests: each `_invalid` branch now refused at POST/PATCH; chain with plans of another semester → 400; changing `semester` of a chain whose plans stay behind → 400; unfinished chain → 201; inactive invalid → 400; adapter tests unchanged and green; `check_constraints` lists local constraint 1.
- **Done when:** the editor cannot save a cross-semester chain (checked with `curl` and in the frontend after its phase 2).

### Phase 3 — Demo dataset (1–1½ days)

- §4.3. Tests: `seed_demo --size small` twice with the same seed → identical counts; `--reset` removes only «Демо» rows; no `block` issues; generation on the small demo semester places ≥ 95 % of lessons (recorded, not asserted beyond that).
- Run `--size medium` on the local DB; record placed / unplaced and generation time in the revision log as the **baseline for the optimiser plan**.

### Phase 4 — Docs (¼ day)

- `GLOSSARY.md`: holiday, extra working day, blocked period. `CLAUDE.md`: `seed_demo`, `check_constraints`, legacy commands. Status line.

## 7. Risks

- Decision 3 means adding one holiday to a generated semester wipes its schedule after confirmation. The UI already says so; the finer rule is a candidate for later.
- Stricter validation can make the current frontend fail on save where it silently succeeded (free-text dates, cross-semester chains). Ship with frontend plan 0004 together.
- Production may hold configs or constraints that are now invalid. Run `check_constraints` there and a read-only `validate_config` over its semesters before deploying (add to the runbook of this plan when deploying).

## 8. Estimate

3½–4½ days of backend work.

## Revision log

| Date | Baseline | Change |
|---|---|---|
| 2026-12-06 | `26698bc` | First draft from the coursework roadmap (P1 items 2, 3, 5). |
| 2026-12-06 | `eede2e6` | §9 implemented via omp (T1–T8 + review fixes). Verified: 252 tests OK; `check_constraints` on local DB lists only constraint 1; local semester configs valid. **Optimiser baseline** (`seed_demo --size medium --seed 1 --generate`, local DB): 15 groups, 5 streams, 20 teachers, 6 rooms, 140 plans, 1760 lessons, 554 available slots → placed 1760, unplaced 0, 0.73 s. |

## 9. Tasks for implementation (executable)

Base: branch `p1-fixes` from `origin/main` (plan 0003 is merged into `main`, so phase 0 is done). Baseline: 156 tests green.

**Verify command** (from the repo root, Git Bash): `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py test api` (≈ 2 min). All tests must pass; no existing test may be deleted or weakened.

**Rules for every task:** messages shown to users are in Ukrainian; code identifiers and comments in English. Commit each task separately by explicit path, conventional commits (`feat(calendar): …`, `feat(constraints): …`, `feat(seed): …`, `docs: …`), suffix ` (0004 T<n>)`. Do not touch any file outside the task's list. Do not touch `db.sqlite3`.

**Order:** T1 → T2 → T3 (calendar chain) and T4 → T5 → T6 (constraint chain) may run in parallel, **except that T3 and T5 both edit `api/serializers/schedule.py` — run T5 only after T3 is committed.** T7 needs T2. T8 last.

### T1 — Pure calendar service

Files: `api/services/calendar.py` (new), `api/tests/test_calendar.py` (new, plain `unittest.TestCase` / `SimpleTestCase`, no DB).

```python
WEEKDAYS = {"Monday": 1, "Tuesday": 2, "Wednesday": 3, "Thursday": 4,
            "Friday": 5, "Saturday": 6, "Sunday": 7}

@dataclass(frozen=True)
class FieldError:
    field: str
    detail: str            # Ukrainian
    def as_dict(self) -> dict: return {"field": self.field, "detail": self.detail}

@dataclass(frozen=True)
class PlannedSlot:
    date: datetime.date
    period: int            # 1-based
    start: str             # "HH:MM" as stored
    end: str
    is_available: bool

def unwrap(config) -> dict          # None -> {}; {"generation_config": x} -> x or {}; else the dict itself
def validate_config(config, start: date, end: date) -> list[FieldError]
def plan_slots(config, start: date, end: date) -> list[PlannedSlot]   # assumes a valid config
def slot_inputs(config) -> tuple    # normalised, hashable; for the re-sync comparison
```

`validate_config` (calls `unwrap` first; missing key or `None` value = empty; unknown extra keys ignored). One `FieldError` per problem, in this order of checks; `field` names exactly as below:

| Check | `field` | `detail` |
|---|---|---|
| `end < start` | `end_date` | `Дата завершення раніше за дату початку` |
| config is not a dict | `generation_config` | `Налаштування мають бути об'єктом` (stop further checks) |
| `time_schedule` not a list | `time_schedule` | `Розклад дзвінків має бути списком` |
| row `i` not a 2-item list of `HH:MM` strings (parse with `datetime.strptime(s, "%H:%M")`) | `time_schedule[i]` | `Час має бути у форматі ГГ:ХХ` |
| row `i` with `end <= start` | `time_schedule[i]` | `Кінець пари має бути пізніше за початок` |
| `weekends` not a list, or an item not in `WEEKDAYS` | `weekends` | `Невідомий день тижня: <value>` (or `Вихідні мають бути списком`) |
| `dates_excluded` / `dates_included` not a list | key name | `Має бути списком дат` |
| item `i` not a `YYYY-MM-DD` string (`date.fromisoformat` on a 10-char str) | `<key>[i]` | `Дата має бути у форматі РРРР-ММ-ДД` |
| item `i` outside `[start, end]` | `<key>[i]` | `Дата поза межами семестру` |
| item `i` of `dates_included` also in `dates_excluded` | `dates_included[i]` | `Дата вже є серед виключених` |
| `day_time_excluded` not a dict | `day_time_excluded` | `Має бути словником днів тижня` |
| key not in `WEEKDAYS` | `day_time_excluded.<key>` | `Невідомий день тижня: <key>` |
| value not a list of ints (bool is not int) in `1..len(time_schedule)` | `day_time_excluded.<key>` | `Номери пар мають бути від 1 до <n>` |
| `date_time_excluded` not a dict | `date_time_excluded` | `Має бути словником дат` |
| key not a valid date / outside semester | `date_time_excluded.<key>` | same date messages as above |
| value not a list of ints in `1..len(time_schedule)` | `date_time_excluded.<key>` | `Номери пар мають бути від 1 до <n>` |

An empty `time_schedule` is valid (no slots). When `time_schedule` is invalid, skip the period-range checks.

`plan_slots`: for each date from `start` to `end` inclusive: the date is a working day if `(weekday name not in weekends or date in dates_included) and date not in dates_excluded`. For a working day, one `PlannedSlot` per `time_schedule` row (period = index + 1), `is_available = not (period in day_time_excluded.get(weekday_name, []) or period in date_time_excluded.get(date_iso, []))`. Weekday name from the real date (an extra working Saturday is a Saturday).

`slot_inputs(config)`: `(tuple(tuple(row) for row in time_schedule), tuple(sorted(weekends)), tuple(sorted(dates_excluded)), tuple(sorted(dates_included)), tuple(sorted((k, tuple(sorted(v))) for k, v in day_time_excluded.items())), same for date_time_excluded)`. Must not raise on a malformed stored config: any part of the wrong type becomes `()`; rows/items that are not hashable are converted with `repr`.

Tests (at least): every row of the table produces its `field`; a valid full config gives `[]`; `plan_slots` — weekend skipped, holiday skipped, extra working day on a weekend gets slots with its real weekday, weekly blocked period → `is_available=False` on every such weekday only, dated blocked period → only that date; nested `{"generation_config": {...}}` works; `slot_inputs` equal for reordered lists/dict keys, different for a changed value, no exception for `{"weekends": 5, "dates_excluded": [[1]]}`.

### T2 — `Semester.synchronize_slots` uses the plan (A1, A6)

Files: `api/models/schedule.py` only.

Replace the slot loop with `plan_slots(self.configuration, self.start_date, self.end_date)` (import inside the method to avoid an import cycle if needed): `TimeSlot.objects.update_or_create(semester=self, date=p.date, period_number=p.period, defaults={'start_time': p.start, 'end_time': p.end, 'is_available': p.is_available})`. Keep the existing-lessons guard, the `force_delete` behaviour and the stale-slot handling exactly as they are. Remove the now unused `day_map` code. Tests for this come in T3.

### T3 — Semester serializer and `sync_slots` validation (A4, A5)

Files: `api/exceptions.py`, `api/serializers/schedule.py`, `api/views/schedule.py`, `api/tests/test_semester_calendar.py` (new, `StaffAPITestCase`, factories from `api/tests/factories.py`).

- `api/exceptions.py`: add
  ```python
  class InvalidCalendar(APIException):
      status_code = 400
      default_detail = "Некоректні налаштування календаря семестру"
      default_code = "invalid_calendar"
      def __init__(self, errors):     # list[FieldError]
          self.field_errors = [e.as_dict() for e in errors]
          super().__init__()
  ```
  and in `exception_handler`, next to the `violations` line: `if getattr(exc, "field_errors", None) is not None and isinstance(data, dict): data["errors"] = exc.field_errors`. Body: `{"detail", "code": "invalid_calendar", "errors": [{field, detail}]}`.
- `SemesterSerializer.validate(self, attrs)` (new method): validate when creating, or when updating and any of `generation_config`, `start_date`, `end_date` is in `attrs`. Effective values: `config = attrs['generation_config'] if present else (instance.configuration if instance else {})`, `start/end = attrs.get(...)` falling back to the instance. If `validate_config(...)` returns errors → `raise InvalidCalendar(errors)`. (A legacy invalid config is not re-checked when only `name` or `is_current` changes.)
- Replace `normalize_semester_config` and the 4-tuple in `_slot_inputs`/`update` with `(start_date, end_date, calendar.slot_inputs(config))` for old and new. Delete `normalize_semester_config` (no other users).
- `SemesterViewSet.sync_slots`: after `get_object()`, before the lessons check, run `validate_config(semester.configuration, semester.start_date, semester.end_date)`; errors → `raise InvalidCalendar(errors)`.

Tests: create with `dates_excluded: [d]` → no `TimeSlot` on `d`; create with `day_time_excluded: {"Thursday": [2]}` → every Thursday slot of period 2 has `is_available=False`, others `True`; `date_time_excluded` → only that date; `dates_included` on a Saturday → slots on that Saturday; PATCH that adds a holiday to a semester **without** lessons → slots of that date gone, 200; with lessons and no confirm → 409 `schedule_exists`, nothing changed; with `confirm_schedule_deletion: true` → 200, `deleted_lessons` in body, slots rebuilt; PATCH that only reorders `dates_excluded` / dict keys on a semester with lessons → 200, no 409, lessons kept; each kind of invalid input (one per family: time row, weekday, date format, date outside, date in both, period out of range, `end_date < start_date`) → 400 with `code == "invalid_calendar"` and the expected `errors[0].field`; PATCH `{"name": ...}` on a semester whose stored config is invalid → 200; `POST /semesters/{id}/sync_slots/` with an invalid stored config → 400 `invalid_calendar`; generation (`POST` to the generate route used in `test_generator_errors.py`) does not place lessons on unavailable slots. Existing `test_semester_edit.py` must stay green unchanged.

### T4 — Extract `parse_constraint`

Files: `api/services/scheduling/django_adapter.py` only.

- New public `parse_constraint(constraint, plan_ids) -> tuple[str, object]` returning `(bucket, item)` where `bucket` is one of `"day_offs" | "time_blocks" | "max_daily" | "chains" | "warnings"` and `item` is the `DayOff`/`TimeBlock`/`MaxDaily`/`Chain` or the warning string. Raises `InvalidConstraint` exactly as today. Body = the current per-constraint loop body (`continue` → `return ("warnings", message)`).
- `_warn_room_scope` changes to return the message instead of appending.
- `_parse_constraints` loops, calls `parse_constraint`, appends to the bucket; return value unchanged.
- `_invalid` and the warnings: when `constraint.id is None` (unsaved instance, used by T5), write `Обмеження (` … instead of `Обмеження №None (`; likewise `Ланцюжок пропущено` without the number.
- `_entity` must work on an unsaved instance (it does: it uses related objects).
- No behaviour change: existing tests (`test_generator_errors.py`, `test_generator_invariants.py`, `test_scheduling_core.py`) stay green unchanged.

### T5 — Validate constraints on save (B1, B2, B3)

Files: `api/serializers/schedule.py` (`SemesterConstraintSerializer` only), `api/tests/test_constraint_validation.py` (new). **Start after T3 is committed.**

- Rewrite `SemesterConstraintSerializer.validate(self, data)`:
  1. Effective value for each of `semester, teacher, group, stream, room, configuration, is_active`: `data[k]` if `k in data`, else `getattr(self.instance, k)` if `self.instance`, else `None` (`configuration` default `{}`). This fixes PATCH of only `is_active`/`configuration` on a record with an entity.
  2. Keep the entity rule and its two messages as today (zero entities allowed only for `sequential_lessons`).
  3. Build `candidate = SemesterConstraint(id=self.instance.id if self.instance else None, semester=..., teacher=..., group=..., stream=..., room=..., configuration=..., is_active=...)` (unsaved), `plan_ids = set(StudyPlan.objects.filter(semester=semester).values_list('id', flat=True))`, call `parse_constraint(candidate, plan_ids)`. Let `InvalidConstraint` propagate (it is an `APIException`: 400, `code: invalid_constraint`, `detail` as at generation). Validation runs for active and inactive records alike; an unfinished chain (warning bucket) passes.
  4. Return `data`.
- Tests: POST for each `_invalid` branch (unknown type, `day_off` with day 8, `time_block` with `value` not a dict / weekday 9 / period 0, `max_daily_lessons` with 0, chain with a missing gap, chain with plans of another semester) → 400 `invalid_constraint`; inactive invalid → 400; unfinished chain (`leader_plan_id: null`) → 201; valid ones of every type → 201; PATCH `semester` of a valid chain to another semester while its plans stay behind → 400; PATCH `{"is_active": false}` on a valid teacher constraint → 200 (regression for step 1); a `room`-scoped `day_off` → 201 (warning bucket, as at generation).

### T6 — `check_constraints` command (decision 6)

Files: `api/management/commands/check_constraints.py` (new), tests appended to `api/tests/test_constraint_validation.py` (after T5 is committed).

For every `SemesterConstraint` (active and inactive) ordered by id: `plan_ids` of its semester (cache per semester), `parse_constraint`; on `InvalidConstraint` print one line `"{id}\t{semester_id}\t{type or '-'}\t{detail}"` to stdout. At the end: if none failed, print `Усі обмеження коректні (N)` and return; else `raise CommandError(f"Некоректних обмежень: {n}")` (exit code 1). Read-only. Tests via `call_command` with `StringIO` stdout: one invalid (create with `make_constraint`, bypassing the serializer) is listed and `CommandError` raised; all valid → message, no error.

### T7 — `seed_demo` command (decision 7, §4.3)

Files: `api/management/demo_curriculum.py` (new), `api/management/commands/seed_demo.py` (new), `api/tests/test_seed_demo.py` (new). Do not touch `populate_db.py` / `populate_exams.py`.

Command: `manage.py seed_demo [--size small|medium|large] [--seed 1] [--reset] [--generate]`. Defaults: `small`, seed `1`. All randomness through `random.Random(seed)`; iterate in a fixed order so the same seed gives the same rows.

- `PREFIX = "Демо"`. Every created name/title starts with `PREFIX` (semester, groups `Демо-11` …, streams, teachers `Демо Викладач 01`, subjects, room types, rooms (`title`), class types `Демо лекція`, `Демо практика`, `Демо лабораторна`).
- If any `Semester` with `name__startswith=PREFIX` exists and `--reset` is not given → `CommandError("Демо-дані вже є. Додайте --reset.")`.
- `--reset` deletes, in a transaction, in this order, only rows whose name/title starts with `PREFIX`: study plans of demo semesters (lessons cascade), constraints of demo semesters, demo semesters (slots cascade), streams, groups, teachers, subjects, rooms, room types, class types. Then it seeds again (reset + seed in one run). Print how many of each were deleted.
- Semester: name `Демо семестр 2027`, `2027-02-01` … `2027-05-23` (16 weeks), `configuration = {"time_schedule": [["08:30","09:50"],["10:10","11:30"],["11:50","13:10"],["13:30","14:50"],["15:10","16:30"],["16:40","18:00"]], "weekends": ["Sunday"], "dates_excluded": ["2027-03-08", "2027-05-01"], "dates_included": ["2027-05-09"], "day_time_excluded": {"Wednesday": [6]}, "date_time_excluded": {}}`, `is_current=False`; then `semester.synchronize_slots()`.
- Sizes: groups `small 6`, `medium 15`, `large 30`. Groups of 3 form one stream (a course); group `amount` = `rng.randint(18, 30)`.
- `demo_curriculum.py` holds a plain data table: `SUBJECTS_PER_STREAM = 4`, and per subject `{"lecture": 16, "practice": 16, "lab": 8}` lesson counts; `ROOM_TYPE = {"lecture": "Демо лекційна", "practice": "Демо практична", "lab": "Демо лабораторна"}`; subject name pool (≥ 40 Ukrainian names, `Демо ` + name).
- Plans per stream and subject: one lecture plan to the stream; one practice and one lab plan per group. Teachers: one lecture teacher per subject, practice/lab teachers shared so that each teacher's total `amount` ≤ 0.7 × available slots of the semester (assign greedily to the least-loaded teacher, create a new teacher when none fits under the cap).
- Rooms per type: capacity ≥ largest audience of that type (round up to a multiple of 10); count = `ceil(total lessons of that type / (0.8 × available slots))`, at least 1.
- After seeding: `issues = feasibility_issues(semester)`; any `severity == "block"` → `CommandError` with the details listed (the transaction is rolled back — wrap the whole seed in `transaction.atomic()`). Print a summary: groups, streams, teachers, rooms, plans, total lessons, available slots.
- `--generate`: run `ScheduleGenerator(semester.id).generate()` and print `placed`, `unassigned`, seconds (`time.perf_counter`).

Tests (`TestCase`, `call_command`): small seed creates the expected counts and no `block` issues; running `--reset --seed 1` twice gives identical counts per model and identical sorted group names/amounts; a non-demo group, room and semester created before survive `--reset`; second run without `--reset` → `CommandError`; generation on the small demo semester places ≥ 95 % of lessons (`created / (created + unassigned) >= 0.95`).

### T8 — Docs

Files: `CLAUDE.md`, `GLOSSARY.md`, this plan (`Status` row only).

- `CLAUDE.md`: commands list adds `seed_demo` (flags, what `--reset` deletes) and `check_constraints`; marks `populate_db`, `populate_exams` as legacy (hard-coded ids, interactive). API contract section: semester writes with an invalid calendar → 400 `invalid_calendar` with `errors: [{field, detail}]`; constraint writes are parsed like at generation → 400 `invalid_constraint`; the four calendar keys and their format (decision 1).
- `GLOSSARY.md`, under Planning, after **Time slot**: **Holiday** (a date of the semester with no time slots), **Extra working day** (a weekend date that gets time slots and keeps its real weekday), **Blocked period** (a time slot kept but unavailable for planning, weekly or on one date).
- Plan `Status`: `Phases 1–3 implemented on p1-fixes, not deployed.`
