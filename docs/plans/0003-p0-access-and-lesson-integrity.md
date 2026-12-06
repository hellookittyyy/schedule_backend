# 0003 — P0: access control, checked lesson edits, unplaced-lesson diagnostics

| | |
|---|---|
| Status | Phases 1–4 implemented on `p0-fixes`; not deployed. Deploy runbook in §7. |
| Repo | `schedule_backend`, baseline `dac7f5b` (branch `generator-core`, local only). New branch `p0-fixes` cut from `generator-core`, because phases 2–3 reuse its placement core. |
| Source | Coursework gap analysis 2026-12-06 (last year's paper vs the code), the three P0 items. This is the lead plan; the frontend half is [`schedule_frontend/docs/plans/0003-p0-login-and-checked-moves.md`](../../../schedule_frontend/docs/plans/0003-p0-login-and-checked-moves.md). |
| Scope | **Local only** until the user's go-ahead. Phase 1 changes the contract for every write, so backend phase 1 and frontend phase 1 ship to production **together** (§7). |

## 1. Goal

Close the three P0 gaps:

- **A. Anyone can change everything.** Any client on the internet can create, edit and delete data, and regenerate the schedule on production.
- **B. Manual edits skip every rule.** A lesson can be dragged into a slot where its teacher, group or room is already busy.
- **C. Unplaced lessons have no explanation.** Generation can leave many lessons unplaced, and nothing tells the user why. The local diagnosis (§2.C) shows the cause is **infeasible input data, not the algorithm**. So the fix is diagnostics; the algorithm work is a separate feature plan.

## 2. Findings (checked in code and on the local DB, 2026-12-06)

### A. Access

| # | Finding | Where |
|---|---|---|
| A1 | No authentication or permission classes. `REST_FRAMEWORK` sets only the exception handler, so DRF defaults to `AllowAny` on every viewset, `POST /generate-schedule/`, `sync_slots` and `set_current`. | `config/settings.py:115-117` |
| A2 | `CORS_ALLOW_ALL_ORIGINS = True` overrides the `CORS_ALLOWED_ORIGINS` read from `.env` two screens above it. Any website can call the API from a visitor's browser. | `config/settings.py:13`, `:113` |
| A3 | Unsafe defaults if `.env` is missing: `DEBUG` defaults to `True`, `SECRET_KEY` to `django-insecure-dev-key`. | `config/settings.py:8-9` |
| A4 | The frontend sends no credentials and has no login (`schedule_frontend/assets/js/api.js:9-13`). The public page reads `/groups/`, `/teachers/`, `/streams/`, `/study_plans/` and `/lessons/` (`schedule_frontend/js/public.js`). |

### B. Manual lesson edits

`LessonViewSet` is a plain `ModelViewSet` (`api/views/schedule.py:66-81`); `LessonSerializer` has no `validate` (`api/serializers/schedule.py:169-185`). The admin grid sends `PATCH {time_slot}` on drop and `PATCH {room}` from the drawer (`schedule_frontend/admin/schedule/schedule.js:333-345`, `:394`).

| # | What a PATCH accepts today |
|---|---|
| B1 | A slot where the lesson's **teacher** already teaches. |
| B2 | A slot where the **group**, or any group of the lesson's **stream**, already has a lesson. |
| B3 | A slot from **another semester**, or one with `is_available=False`. |
| B4 | A move that keeps the old room although that room is busy in the new slot. Only the `unique_together = [room, time_slot]` validator stops it, with DRF's English message (`api/models/schedule.py`, `Lesson.Meta`). |
| B5 | A room of the wrong type or too small for the group/stream. |
| B6 | A move that breaks a semester constraint (day off, time block, daily maximum, chain order, one exam per group per day). |
| B7 | A time or room change on a **locked** lesson: only the UI blocks it (`schedule.js:336`). |
| B8 | A change of `study_plan` on an existing lesson. |

### C. Unplaced lessons (read-only run of `build_snapshot` + `plan_semester` on the local DB)

| Semester | Slots / days | Demand | Placed / unplaced | Cause of every unplaced lesson |
|---|---|---|---|---|
| 1 «1 семестр … Екзаменаційна сесія», 2026-12-29 → 2027-01-11 | 72 / 12 | 294 | 175 / 119 | Teacher «К» (id 14) has 160 lessons in plans and teacher «Д» (id 9) has 80, but the semester has only **72 slots**. Each of their unplaced lessons fails on «teacher busy» in all 72 slots. The semester is a two-week exam session holding a full term of lectures and labs. |
| 4 «2 семестр 2025/2026» | 362 / 90 | 1055 | 959 / 96 | All 96 are six lab plans (16 each) of group 2.4, **35 students**. The largest lab room (type 2) holds **32**, so no room ever fits. |

So the generator does what it can; the data cannot be satisfied. The frontend preflight already warns about «Планів без відповідної аудиторії» (`schedule_frontend/assets/js/checks.js:105`) but only as a warning, and nothing checks teacher or group load against the slots available.

### Found along the way

- **BUG-2 (`'charmap' codec can't encode`) cause confirmed.** On Windows the console encoding is cp1252; anything that writes Cyrillic to stdout fails. Reproduced with `manage.py shell -c "print(Semester.objects.first().name)"`. On `generator-core` the `print`s are gone and `logging` swallows encode errors, so generation no longer fails, but the log line is lost. Fix outside this plan: run with `PYTHONUTF8=1` (add to `CLAUDE.md` and `.claude/launch.json`), or give the logger a UTF-8 stream handler.
- `sync_slots` pre-checks lessons with `study_plan__semester`, the model uses `time_slot__semester` (plan 0001 (g), still open).

## 3. Decisions

Marked **(confirm)** where the user should rule before work starts; the default is what the plan implements.

1. **Token authentication** (`rest_framework.authtoken`), sent as `Authorization: Token <key>`. Frontend and API are on different origins (`schedule.velab.space` → `api.velab.space`), and a header token avoids cookie, SameSite and CSRF setup. JWT adds a dependency and refresh logic that a coursework project does not need. `SessionAuthentication` stays as a second class so the browsable API and `/admin/` keep working for development.
2. **One role in P0: staff.** Writes need `is_staff`. Users are created with `createsuperuser` or in `/admin/`. Roles (methodist, teacher) belong to the feature plan.
3. **Reads stay public** (`IsStaffOrReadOnly`): the public page needs them, and the data (names, rooms, the timetable) is public anyway. **(confirm)** Exceptions to consider: `/stats/` and `/semester_constraints/` could be staff-only; the default keeps them public because the admin shell is the only reader and hiding them adds nothing in P0.
4. **Rules for a manual edit come from the placement core**, not from a second copy in the view. The ledger is filled with every **other** lesson of the semester (locked or not), then asked about the target slot and room. One rule set for generation and for the grid.
5. **Two levels of violation:**
   - **conflict** (always refused, 409 `lesson_conflict`): teacher busy, group/stream busy, room busy, slot not in the lesson's semester or unavailable, room of the wrong type or too small, lesson locked;
   - **constraint** (refused with 409 `constraint_violation` unless the request sends `"confirm_constraints": true`): day off, time block, daily maximum, chain order, exam per day. **(confirm)** The admin knows things the constraints don't (a one-off swap), so an override is allowed; the alternative is to refuse these too.
   The generator's daily *balance* limit is a heuristic, not a rule, and is ignored for manual edits.
6. **Room on move.** If the lesson's current room is free and suitable in the new slot, it stays. Otherwise the core's room choice (`_choose_room`) picks one; if none fits → `lesson_conflict` with `no_room`. The response returns the whole lesson, so the client sees the room it got.
7. **Moving to «Не розміщено»** (`time_slot: null`) is always allowed for an unlocked lesson and clears the room.
8. **Unplaced explanations are computed on demand**, not stored: the same per-slot evaluation that drives the grid highlights gives, for an unplaced lesson, the count of slots blocked by each reason. No migration; the reasons reflect the current state, which is what the user can act on.
9. **Feasibility is a pure function over the snapshot** (`scheduling/feasibility.py`), Django-free like the core, and answers before generation.

## 4. Design

### 4.1 Access (phase 1)

- `INSTALLED_APPS += ["rest_framework.authtoken"]` (adds one migration from DRF, `authtoken_token`).
- `REST_FRAMEWORK`: `DEFAULT_AUTHENTICATION_CLASSES = [TokenAuthentication, SessionAuthentication]`, `DEFAULT_PERMISSION_CLASSES = ["api.permissions.IsStaffOrReadOnly"]`, `DEFAULT_THROTTLE_RATES = {"login": "10/min"}`.
- `api/permissions.py`: `IsStaffOrReadOnly` — safe methods for anyone, the rest for `is_authenticated and is_staff`.
- `api/views/auth.py`, routes in `api/urls.py`:
  - `POST /auth/login/` `{username, password}` → `200 {token, user: {id, username, is_staff}}`; wrong credentials → 400 `{"detail": "Невірний логін або пароль", "code": "invalid_credentials"}`; a non-staff user → 403 `not_staff`. `ScopedRateThrottle` scope `login`.
  - `POST /auth/logout/` → deletes the token, 204.
  - `GET /auth/me/` → the user, or 401.
- Unauthenticated write → 401 `not_authenticated`, non-staff → 403 `permission_denied` (DRF codes; the handler already copies them into `code`).
- Settings: delete `CORS_ALLOW_ALL_ORIGINS = True`; the local default for `CORS_ALLOWED_ORIGINS` becomes `http://localhost:5500,http://127.0.0.1:5500` (the dev server); `DEBUG` defaults to `False`; with `DEBUG=False` and the insecure default key, startup raises `ImproperlyConfigured`. Local `.env` gets `DEBUG=True` explicitly.

### 4.2 Lesson rules (phase 2)

- `OccupancyLedger.violations(plan, slot, room) -> list[Violation]` beside `fits`. `Violation(code, level, detail)` where `level` is `conflict` or `constraint`; codes: `teacher_busy`, `group_busy`, `stream_busy`, `room_busy`, `room_type`, `room_capacity`, `slot_unavailable`, `slot_other_semester`, `day_off`, `time_block`, `max_daily`, `chain_order`, `exam_per_day`, `no_room`. `fits()` is rewritten on top of it (`not any(...)`), so generation and edits cannot drift; the existing invariant tests guard that.
- `scheduling/lesson_rules.py` (Django side): `ledger_without(lesson)` builds the snapshot of the lesson's semester and books every other lesson; `check_move(lesson, slot, room) -> MoveResult(room, violations)` applies decision 6.
- `LessonSerializer.validate` (update and create): refuses B7 (`lesson_locked`; only `is_locked` may change on a locked lesson) and B8 (`study_plan` read-only on update), then calls `check_move`. Conflicts → `LessonConflict` (409, `code: lesson_conflict`); only constraint violations and no `confirm_constraints` → `ConstraintViolation` (409). Both bodies carry `violations: [{code, level, detail}]`, `detail` in Ukrainian naming the other lesson (e.g. «Викладач К у цей час веде "Бази даних" у групи 3.2»).
- `GET /lessons/{id}/slots/` → `{"slots": [{"slot": id, "status": "ok"|"constraint"|"conflict", "room": id|null, "codes": [...]}], "summary": {"teacher_busy": 72, ...}}`. One snapshot build, then every slot of the semester through `violations`. `summary` is the «why unplaced» answer (decision 8).
- The write and the check run in one `transaction.atomic()`.

### 4.3 Feasibility (phase 3)

- `scheduling/feasibility.py`: `check(snapshot) -> list[Issue]`, `Issue(code, severity, entity, detail, numbers)`:
  - `teacher_overload` (block): lessons demanded > slots where the teacher may teach (slots minus their day offs and time blocks, capped by their daily maximum × days);
  - `group_overload` (block): the same for a group, counting its stream plans;
  - `no_room` (block): no room of the required type with capacity ≥ audience; `numbers` carries the largest such capacity;
  - `room_type_overload` (warn): lessons needing a room type > rooms of that type × slots.
- `GET /semesters/{id}/feasibility/` → `{"issues": [...]}`. The generate response adds the same `issues`, so a run that leaves lessons unplaced says why.

## 5. Frontend impact

All in the frontend plan 0003: login page, token header, 401 handling (phase 1); grid highlights from `/lessons/{id}/slots/`, 409 handling and the constraint override (phase 2); feasibility in the preflight and «Чому не розміщено» in the lesson drawer (phase 3). Existing calls keep working once the request carries a staff token.

## 6. Phases

### Phase 0 — Branch and baseline (¼ day)

- Back up `db.sqlite3` (`db.sqlite3.bak-<date>-pre-plan0003`), branch `p0-fixes` from `generator-core`, `manage.py test api` green, record the count.

### Phase 1 — Access (1 day)

- §4.1. Existing tests write anonymously: add a staff-authenticated base class in `api/tests/` and move the suites to it.
- New tests `test_access.py`: anonymous GET 200 on the public routes; anonymous POST/PATCH/DELETE/generate → 401 JSON; non-staff → 403; staff → OK; login/logout/me; wrong password 400; throttle 429; token header accepted cross-origin from `localhost:5500` (CORS preflight allows `authorization`).
- Create a local staff user; record how in `CLAUDE.md`.
- **Done when:** tests green; `curl -X DELETE /api/rooms/1/` without a token → 401 JSON; with a token → as before.

### Phase 2 — Checked lesson edits (1½–2 days)

- §4.2. Tests `test_lesson_rules.py`, one per row of §2.B and per code, plus: room kept when free, room replaced when busy, `no_room`, override with `confirm_constraints`, move to null, `fits()` and `violations()` agree on random slots (property test over a factory semester), `/slots/` query count stays constant as lessons grow.
- **Done when:** tests green; on the local DB a PATCH onto a busy teacher's slot returns 409 with a Ukrainian reason.

### Phase 3 — Feasibility and unplaced reasons (1 day)

- §4.3. Pure tests for each issue code; adapter test for the endpoint.
- **Done when:** on the local DB, semester 1 reports `teacher_overload` for К (160 > 72) and Д (80 > 72); semester 4 reports `no_room` for the six lab plans of 2.4 (35 > 32); `/lessons/{id}/slots/` for an unplaced lab of 2.4 shows `no_room` in its summary.

### Phase 4 — Docs (¼ day)

- `GLOSSARY.md`: conflict, constraint violation, feasibility issue. `CLAUDE.md`: auth, local user, `PYTHONUTF8`. Status line here.

## 6a. Phase 1 — executable tasks

Baseline on `p0-fixes`: `manage.py test api` → 87 tests OK (Django 6.0.2, DRF 3.16.1). Decisions 3 and 5 confirmed by the user as written.

**Verify command** (Git Bash, repo root): `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py test api` — must end `OK` with more than 87 tests. Also `.venv/Scripts/python.exe manage.py makemigrations --check --dry-run` → no changes.

**Do not touch:** `db.sqlite3`, `.env`, `staticfiles/`, anything under `scheduling/` or `api/services/`, any model. Do not run `migrate` on the real DB (tests build their own). Commit by explicit path, conventional commits, **no `Co-Authored-By` or other attribution lines**.

### T1 — settings (`config/settings.py`, `.env.example`)

- `DEBUG = os.getenv('DEBUG', 'False') == 'True'`.
- Directly after `DEBUG`: if `not DEBUG and SECRET_KEY == 'django-insecure-dev-key'` → `raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is False")` (`from django.core.exceptions import ImproperlyConfigured`).
- `CORS_ALLOWED_ORIGINS` default → `'http://localhost:5500,http://127.0.0.1:5500'`.
- Delete the line `CORS_ALLOW_ALL_ORIGINS = True`. Leave `CORS_ALLOW_HEADERS` at the corsheaders default (it includes `authorization`).
- `INSTALLED_APPS`: add `'rest_framework.authtoken'` right after `'rest_framework'`.
- `REST_FRAMEWORK`:
  ```python
  REST_FRAMEWORK = {
      'EXCEPTION_HANDLER': 'api.exceptions.exception_handler',
      'DEFAULT_AUTHENTICATION_CLASSES': [
          'rest_framework.authentication.TokenAuthentication',
          'rest_framework.authentication.SessionAuthentication',
      ],
      'DEFAULT_PERMISSION_CLASSES': ['api.permissions.IsStaffOrReadOnly'],
      'DEFAULT_THROTTLE_RATES': {'login': '10/min'},
  }
  ```
  `TokenAuthentication` must stay first: it makes anonymous writes answer 401 (not 403).
- `.env.example`: no value changes; it is already production-shaped.

### T2 — permission (`api/permissions.py`, new)

```python
class IsStaffOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        return bool(user and user.is_authenticated and user.is_staff)
```

### T3 — auth views (`api/views/auth.py` new, `api/urls.py`)

All three are `APIView`s.

- `LoginView` — `authentication_classes = []`, `permission_classes = [AllowAny]`, `throttle_classes = [ScopedRateThrottle]`, `throttle_scope = 'login'`. `POST {username, password}`:
  - missing field or `django.contrib.auth.authenticate(request, username=..., password=...)` returns `None` → `400 {"detail": "Невірний логін або пароль", "code": "invalid_credentials"}`;
  - user found but `not user.is_staff` → `403 {"detail": "Обліковий запис не має прав адміністратора", "code": "not_staff"}`;
  - else `token, _ = Token.objects.get_or_create(user=user)` → `200 {"token": token.key, "user": {"id", "username", "is_staff"}}`.
- `LogoutView` — `permission_classes = [IsAuthenticated]`. `POST` → `Token.objects.filter(user=request.user).delete()` → `204` empty.
- `MeView` — `permission_classes = [IsAuthenticated]`. `GET` → `200 {"id", "username", "is_staff"}`; anonymous → 401 (DRF does this).
- `api/urls.py`: add `path('auth/login/', LoginView.as_view(), name='auth-login')`, `path('auth/logout/', ...name='auth-logout')`, `path('auth/me/', ...name='auth-me')` to `urlpatterns`. Import from `api.views.auth`, the same way `generation` and `dashboard` are imported.
- No other view changes: every existing viewset and `GenerateScheduleView` / `DashboardStatsView` pick up the default permission.

### T4 — move existing tests to a staff client (`api/tests/base.py` new; edit `test_generator_errors.py`, `test_generator_invariants.py`, `test_lesson_filters.py`, `test_protected_deletes.py`, `test_routes.py`, `test_semester_edit.py`)

- `base.py`:
  ```python
  class StaffAPITestCase(APITestCase):
      def setUp(self):
          super().setUp()
          self.staff_user = User.objects.create_user('staff', password='pw', is_staff=True)
          self.client.force_authenticate(self.staff_user)
  ```
  (`User = get_user_model()`).
- Every `APITestCase` subclass in the six files listed inherits from `StaffAPITestCase` instead. Where a class defines its own `setUp` (`test_lesson_filters.py:28`, `test_routes.py:11`), its first line becomes `super().setUp()`.
- Change **only** the base class and the `super().setUp()` lines. No assertion, expected value or test body changes. `test_scheduling_core.py` (SimpleTestCase) and `test_migration_0021.py` (TransactionTestCase) stay as they are.
- After T1–T3 + T4 the 87 old tests must all pass.

### T5 — access tests (`api/tests/test_access.py`, new)

Use plain `APITestCase` (anonymous client). `setUp` calls `django.core.cache.cache.clear()` (throttle state lives in the cache). Users: `staff` (is_staff=True) and `plain` (is_staff=False), both with password `pw`. Data: one room via `factories.make_room()` (it creates its room type).

Tests, one method each:
1. Anonymous `GET` → 200 on `/api/groups/`, `/api/teachers/`, `/api/streams/`, `/api/study_plans/`, `/api/lessons/`, `/api/rooms/`, `/api/semesters/`, `/api/stats/` (use `reverse` names where they exist, else literal paths).
2. Anonymous `POST /api/rooms/`, `PATCH` and `DELETE /api/rooms/{id}/`, `POST /api/generate-schedule/` → 401, JSON body with `code == "not_authenticated"`; the room still exists afterwards.
3. `plain` authenticated by token header → `DELETE /api/rooms/{id}/` → 403, `code == "permission_denied"`.
4. `staff` with token header `HTTP_AUTHORIZATION='Token <key>'` → `DELETE /api/rooms/{id}/` → 204.
5. Login success → 200, body has `token` and `user.is_staff is True`; the token then authenticates `GET /api/auth/me/` → 200 with `username == "staff"`.
6. Login wrong password → 400, `code == "invalid_credentials"`; missing password → 400 same code.
7. Login as `plain` → 403, `code == "not_staff"`, and no `Token` row was created for `plain`.
8. Logout with token → 204, `Token.objects.filter(user=staff).exists()` is False, and the same token on `/api/auth/me/` → 401.
9. Anonymous `GET /api/auth/me/` → 401.
10. Throttle: 10 wrong logins → each 400, the 11th → 429.
11. CORS preflight, under `@override_settings(CORS_ALLOWED_ORIGINS=['http://localhost:5500'])`: `OPTIONS /api/rooms/1/` with `HTTP_ORIGIN='http://localhost:5500'`, `HTTP_ACCESS_CONTROL_REQUEST_METHOD='PATCH'`, `HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization, content-type'` → header `access-control-allow-origin == 'http://localhost:5500'` and `authorization` in `access-control-allow-headers`. A second request from `HTTP_ORIGIN='https://evil.example'` → no `access-control-allow-origin` header.

### T6 — docs (`CLAUDE.md`)

Add a section «Auth» after «Run locally»: writes need a staff user's token (`Authorization: Token <key>`), reads are public; get a token with `POST /api/auth/login/`; create a local staff user with `.venv\Scripts\python.exe manage.py createsuperuser`; local `.env` must set `DEBUG=True` and `CORS_ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500`; run `manage.py migrate` once for the `authtoken` table. Update the plan's Status line to «Phase 1 implemented on `p0-fixes`».

**Order:** T1, T2, T3 together (one commit `feat(auth): ...`), then T4 (`test: ...`), T5 (`test(auth): ...`), T6 (`docs: ...`). T4 must land in the same run as T1, because T1 alone makes 30-odd old tests fail.

## 6b. Phase 2 — executable tasks

Baseline: phase 1 done (`f9de0e0`), 99 tests OK. Local DB generation baseline (read-only `build_snapshot` + `plan_semester`): semester 1 → 175 placed / 119 unplaced, semester 4 → 959 / 96.

**Verify command** (Git Bash, repo root):
1. `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py test api` → `OK`, more than 99 tests.
2. `.venv/Scripts/python.exe manage.py makemigrations --check --dry-run` → no changes.
3. Generation unchanged (read-only, writes nothing):
   `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py shell -c "from api.models import Semester; from api.services.scheduling.django_adapter import build_snapshot; from api.services.scheduling.placement import plan_semester; [print(s.id, len(r.placed), len(r.unassigned)) for s in Semester.objects.filter(id__in=[1,4]).order_by('id') for r in [plan_semester(build_snapshot(s))]]"` → exactly `1 175 119` and `4 959 96`.

**Do not touch:** `db.sqlite3`, `.env`, `staticfiles/`, models, migrations, `placement.py` except where T1 says, any frontend file. Commit by explicit path, conventional commits, **no `Co-Authored-By` or other attribution lines**. Never push.

**Settled design decisions (do not re-decide):**
- **Chains on a manual move** use "any" semantics: a follower lesson may go into slot S if *some* booked lesson of the leader plan `L` satisfies `_chain_allows(L, S, gap)`; no leader lesson booked → `chain_order`. Generation keeps today's "latest leader slot" semantics. Only the follower side is checked; moving a leader lesson does not check its followers (P0 limit, write it in the GLOSSARY later).
- **Daily balance** is ignored on manual moves (`ignore_daily_balance=True`), checked in generation as today.
- **DRF's `UniqueTogetherValidator`** on `(room, time_slot)` is removed from `LessonSerializer` (`Meta.validators = []`): it runs before `validate()` and would refuse a move whose old room is busy before the server can pick a free one. The new check reports `room_busy`; the DB constraint stays as the last guard.
- **Locked lessons:** a request that changes `time_slot` or `room` of a lesson whose stored `is_locked` is True → 409 `lesson_conflict` with `lesson_locked`, even if the same request also sends `is_locked: false` (unlock first, then move). A request changing only `is_locked` is never checked.
- **`study_plan` on update** differing from the stored one → 400 `{"study_plan": ["Навчальний план заняття змінювати не можна"]}`.
- **`confirm_constraints`** is read from `self.initial_data` (`is True` only); it is not a model field.

#### T1 — core: violations in the ledger (`api/services/scheduling/ledger.py`, `api/services/scheduling/placement.py`)

- In `ledger.py` add a frozen dataclass `Violation(code: str, level: str, detail: str)` with `as_dict()` → `{"code", "level", "detail"}`, plus module constants `CONFLICT = "conflict"`, `CONSTRAINT = "constraint"`.
- The ledger records who occupies what, so messages can name the other lesson: replace the per-slot sets with dicts `slot_id -> {entity_id: plan_id}` for teachers, groups, streams and rooms (`book()` fills them; a room booked by `book_locked` with an unknown plan still records the plan id it was booked for). Also keep `self._plan_slots = defaultdict(list)` (plan_id → every SlotSpec booked for it), filled in `book()`. Keep `_latest` as is.
- `violations(plan, slot, *, ignore_daily_balance=False, chain_any=False, first_only=False) -> list[Violation]` — same checks and same order as today's `fits`, each producing one Violation; when `first_only` it returns right after the first one. Codes, levels and Ukrainian `detail` (use `self._label(plan_id)` = that plan's `label`, or `"інше заняття"` if unknown):

  | code | level | detail |
  |---|---|---|
  | `daily_balance` | constraint | `Перевищено денний баланс генерації` (only when not `ignore_daily_balance`) |
  | `teacher_busy` | conflict | `Викладач у цей час уже веде: {label}` |
  | `group_busy` | conflict | `Група в цей час уже має заняття: {label}` |
  | `stream_busy` | conflict | `Потік у цей час уже має заняття: {label}` |
  | `day_off` | constraint | `Вихідний день за обмеженням семестру` |
  | `time_block` | constraint | `Заборонений час за обмеженням семестру` |
  | `max_daily` | constraint | `Досягнуто ліміт {limit} занять на день` |
  | `chain_order` | constraint | leader not booked: `Спершу треба розмістити «{leader label}»`; else `Порушено порядок: заняття має йти після «{leader label}»` |
  | `exam_per_day` | constraint | `У групи вже є екзамен цього дня` |

  With `chain_any=True` the chain check passes if any slot in `self._plan_slots[leader_id]` satisfies `_chain_allows`; otherwise it uses `_latest` exactly as today.
- `fits(plan, slot, ignore_daily_balance=False)` becomes `return not self.violations(plan, slot, ignore_daily_balance=ignore_daily_balance, first_only=True)`.
- `room_violations(plan, room, slot) -> list[Violation]`: `room_type` (conflict, `Аудиторія не відповідає потрібному типу`) when `plan.room_type_id is not None and room.type_id != plan.room_type_id`; `room_capacity` (conflict, `Аудиторія замала: {room.capacity} місць на {plan.audience} студентів`) when `room.capacity < plan.audience`; then the occupancy part (below).
- `_room_occupancy_violations(room, slot)`: `room_busy` (conflict, `Аудиторія в цей час зайнята: {label}`) and room `max_daily` (constraint, same text as above). `room_free(room, slot)` becomes `return not self._room_occupancy_violations(room, slot)`.
- `placement.py`: no logic change. `_choose_room` keeps working through `room_free`. Rename nothing; `lesson_rules` imports `_choose_room` from it.
- Generation must not change: verify step 3 must print exactly the baseline numbers, and every existing test passes unchanged.

#### T2 — occupancy snapshot (`api/services/scheduling/django_adapter.py`)

- Refactor `build_snapshot(semester)` into `_build(semester, *, occupied_lessons, require_slots)` with `build_snapshot(semester)` calling it with today's locked-lessons queryset and `require_slots=True` (behaviour identical).
- New `build_occupancy_snapshot(semester, exclude_lesson_id=None) -> Snapshot`: same, but `occupied_lessons` = every lesson of the semester (`study_plan__semester=semester`) with `time_slot__isnull=False`, excluding `exclude_lesson_id`; `require_slots=False` (no `NoTimeSlots`). These go into `Snapshot.locked`, so `OccupancyLedger.book_locked()` books them all. Unavailable slots of those lessons go into `locked_slots` as today. `remaining` values are irrelevant here.
- Export `_slot_spec` usage stays internal; `lesson_rules` may import `_slot_spec`.

#### T3 — rules for one lesson (`api/services/scheduling/lesson_rules.py`, new, Django side)

```python
@dataclass
class MoveResult:
    room: Room | None          # model instance to save (None when unplaced or no room fits)
    violations: list[Violation]

def check_move(*, study_plan, slot, current_room, requested_room, exclude_lesson_id) -> MoveResult
def slot_report(lesson) -> dict
```
`check_move`:
1. `slot is None` → `MoveResult(None, [])`.
2. `slot.semester_id != study_plan.semester_id` → `[Violation("slot_other_semester", CONFLICT, "Пара належить іншому семестру")]`, room `current_room`; return.
3. `not slot.is_available` → `[Violation("slot_unavailable", CONFLICT, "Ця пара недоступна для планування")]`; return.
4. `snapshot = build_occupancy_snapshot(study_plan.semester, exclude_lesson_id)`; `ledger = OccupancyLedger(snapshot, daily_limit=0)`; `ledger.book_locked()`; `plan` = the PlanSpec with `id == study_plan.id`; `spec = _slot_spec(slot)`.
5. `violations = ledger.violations(plan, spec, ignore_daily_balance=True, chain_any=True)`.
6. Room (decision 6): if `requested_room` is not None → `violations += ledger.room_violations(plan, RoomSpec(requested_room.id, requested_room.room_type_id, requested_room.capacity), spec)`; room = `requested_room`. Else if `current_room` is not None and `ledger.room_violations(plan, <spec of current_room>, spec)` is empty → room = `current_room`. Else `chosen = _choose_room(snapshot, ledger, plan, spec)`; None → append `Violation("no_room", CONFLICT, "Немає вільної аудиторії потрібного типу й місткості")`, room None; else room = `Room.objects.get(pk=chosen.id)`.

`slot_report(lesson)` (one snapshot, one ledger, no per-slot queries): for every slot in `snapshot.slots` (available slots of the semester, in order) compute the same as steps 5–6 with `current_room=lesson.room`, `requested_room=None`, but keep the room as an id from the RoomSpec (no ORM). Each entry: `{"slot": id, "status": "conflict" if any conflict else "constraint" if any violation else "ok", "room": room_id_or_None, "codes": [unique codes in order]}`. `summary` = `{code: number of slots whose codes include it}`. Return `{"lesson": lesson.id, "locked": lesson.is_locked, "slots": [...], "summary": {...}}`. Locked lessons still get the report (the client decides).

#### T4 — errors (`api/exceptions.py`)

- `LessonConflict(APIException)`: 409, `default_code = "lesson_conflict"`; `ConstraintViolation(APIException)`: 409, `default_code = "constraint_violation"`. Both `__init__(self, violations)`: `self.violations = [v.as_dict() for v in violations]`; `detail` = the violations' `detail`s joined with `"; "`.
- In `exception_handler`, after the `code` step: `if getattr(exc, "violations", None) is not None and isinstance(data, dict): data["violations"] = exc.violations`.

#### T5 — serializer and view (`api/serializers/schedule.py`, `api/views/schedule.py`)

- `LessonSerializer.Meta.validators = []`. Add `validate(self, attrs)`:
  - update: study_plan check (decision above); `moving` = `time_slot` in attrs and differs from the stored one, or `room` in attrs and differs from the stored one; not moving → return attrs; stored `is_locked` → raise `LessonConflict([Violation("lesson_locked", CONFLICT, "Заняття закріплене: спершу зніміть закріплення")])`; `slot = attrs.get("time_slot", instance.time_slot)`, `study_plan = instance.study_plan`, `current_room = instance.room`, `exclude = instance.id`.
  - create: `study_plan = attrs["study_plan"]`, `slot = attrs.get("time_slot")`, `current_room = None`, `exclude = None`.
  - `requested_room = attrs.get("room")` only when `"room"` is in attrs, else None.
  - `slot is None` → `attrs["room"] = None`; return attrs.
  - `result = check_move(...)`; conflicts → `raise LessonConflict(conflicts)`; else constraint violations and not `self.initial_data.get("confirm_constraints") is True` → `raise ConstraintViolation(constraints)`; else `attrs["room"] = result.room`; return attrs.
- `LessonViewSet`: wrap `create` and `update` in `transaction.atomic()` (override, call `super()`). Add `@action(detail=True, methods=["get"]) def slots(self, request, pk=None)` → `Response(slot_report(self.get_object()))`. Route: `/api/lessons/{id}/slots/`.

#### T6 — tests (`api/tests/test_lesson_rules.py` new, `api/tests/test_scheduling_core.py`)

`test_lesson_rules.py`: `StaffAPITestCase`; a semester via `make_semester()` + `synchronize_slots()`, slots `s1, s2, s3` = the first three by `(date, period_number)` (same day, periods 1–3). One test per case, each asserting status code, `code`, and the violation codes:
1. teacher busy (another plan, same teacher, in target slot) → 409 `lesson_conflict` `teacher_busy`;
2. group busy → `group_busy`; 3. stream busy (a stream plan containing the lesson's group occupies the slot) → `group_busy` or `stream_busy` present;
4. slot from another semester → `slot_other_semester`; 5. slot `is_available=False` → `slot_unavailable`;
6. old room busy in target slot, another suitable room free → 200 and the response `room` is the other room;
7. old room free in target slot → 200, room unchanged;
8. no suitable room free → 409 `no_room`;
9. PATCH `room` to a room of the wrong type → `room_type`; too small → `room_capacity`; busy → `room_busy`;
10. a teacher `day_off` constraint on the target weekday → 409 `constraint_violation` `day_off`; same request with `confirm_constraints: true` → 200;
11. `time_block`, `max_daily_lessons` (teacher limit 1 with another lesson that day), exam-per-day (two exam plans, same group, same day), chain (`sequential_lessons` gap 1: follower moved to a slot not right after any leader lesson) → `constraint_violation` with the matching code;
12. locked lesson: PATCH `time_slot` → 409 `lesson_locked`; PATCH `{time_slot, is_locked: false}` → also 409; PATCH `{is_locked: false}` → 200;
13. PATCH `study_plan` → 400;
14. PATCH `time_slot: null` → 200, `room` null;
15. anonymous PATCH → still 401 (no regression);
16. the 409 body has `detail` (non-empty Ukrainian string), `code`, `violations[]` with `code/level/detail`;
17. `GET /api/lessons/{id}/slots/`: statuses per slot match a hand-built case (one ok, one conflict, one constraint), `summary` counts, `room` per ok slot; anonymous GET allowed;
18. `/slots/` query count is the same for a semester with 3 and with 20 other lessons (`CaptureQueriesContext`, assert equal counts).
`test_scheduling_core.py`: add `ViolationsTests(SimpleTestCase)`: for a seeded random set (`random.Random(0)`, 200 cases) of plans/slots/bookings/constraints built with the module's helpers, `ledger.fits(p, s, ignore)` equals `not ledger.violations(p, s, ignore_daily_balance=ignore)` for both values of `ignore`; plus one test per code that the right code is produced.

#### T7 — docs (`CLAUDE.md`, this plan's Status line)

`CLAUDE.md` «API contract rules»: lesson writes are checked; 409 `lesson_conflict` / `constraint_violation` with `violations[]`; `confirm_constraints: true` overrides constraint violations only; `GET /api/lessons/{id}/slots/`. Status → «Phases 1–2 implemented on `p0-fixes`».

**Order and commits:** T1 (`feat(scheduling): ...`), T2+T3 (`feat(scheduling): ...`), T4+T5 (`feat(lessons): ...`), T6 (`test(lessons): ...`), T7 (`docs: ...`). Verify step 3 after T1 and again at the end.

## 6c. Phase 3 — executable tasks

Baseline: phase 2 done (`cd759e2`), 137 tests OK; generation baseline `1 175 119` / `4 959 96` (§6b).

**Verify command** (Git Bash, repo root): steps 1–3 of §6b (tests now > 137), plus
4. `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py shell -c "from api.models import Semester; from api.services.scheduling.django_adapter import feasibility_issues; [print(s.id, i['code'], i['entity']['name'], i['numbers']) for s in Semester.objects.filter(id__in=[1,4]).order_by('id') for i in feasibility_issues(s)]"` → semester 1 lists `teacher_overload` for «К» `{'demand': 160, 'capacity': 72}` and «Д» `{'demand': 80, 'capacity': 72}`; semester 4 lists six `no_room` lines for group 2.4's lab plans with `{'audience': 35, 'largest': 32}`. Other issues may appear; report them.

**Do not touch:** `db.sqlite3`, `.env`, `staticfiles/`, models, migrations, `ledger.py`, `placement.py`, `lesson_rules.py`, any frontend file. Commit by explicit path, conventional commits, **no `Co-Authored-By` or other attribution lines**. Never push.

**Settled design decisions (do not re-decide):**
- Feasibility runs on the **generation** snapshot (locked lessons booked, the rest to be placed). A plan's demand = `plan.remaining` + the number of `snapshot.locked` entries with its `plan_id` (= its total `amount`).
- Slot capacity of an entity counts only `snapshot.slots` (available slots); constraints of the **same scope and entity** reduce it: a slot is lost if its weekday is in a matching `DayOff`, or `(weekday, period)` is in a matching `TimeBlock`. A matching `MaxDaily` caps each date at `min(slots left that date, limit)`. Teacher capacity uses `scope == "teacher"` constraints only; group capacity uses `scope == "group"` only (stream-scoped constraints are ignored here; P0 limit).
- One plan lesson takes one slot of the teacher and one slot of every group in `plan.group_ids` (stream plans count for each of their groups).
- `no_room` follows `_choose_room`'s static rules: a room fits if `plan.room_type_id is None or room.type_id == plan.room_type_id` and `room.capacity >= plan.audience`. Reported per plan with demand > 0 that no room fits; `largest` = max capacity among rooms of the required type (any type if `room_type_id is None`), `0` if there are none.
- `room_type_overload` (warn): for each `room_type_id` used by plans, demand = sum of demand of plans needing it; capacity = (rooms of that type) × `len(snapshot.slots)`; reported when demand > capacity.
- Names come from the adapter (the core is Django-free): `check(snapshot, names)` where `names` is a dict keyed `("teacher", id)`, `("group", id)`, `("room_type", id)` → display string; missing → `f"№{id}"`. Plans use `plan.label`.
- Order of the result: severity (`block` before `warn`), then code in the order `teacher_overload, group_overload, no_room, room_type_overload`, then entity id.

#### T1 — core (`api/services/scheduling/feasibility.py`, new, Django-free)

```python
@dataclass(frozen=True)
class Issue:
    code: str        # teacher_overload | group_overload | no_room | room_type_overload
    severity: str    # "block" | "warn"
    entity: dict     # {"type": "teacher"|"group"|"plan"|"room_type", "id": int, "name": str}
    detail: str      # Ukrainian sentence
    numbers: dict    # overload: {"demand", "capacity"}; no_room: {"audience", "largest"}
    def as_dict(self) -> dict: ...

def check(snapshot, names=None) -> list[Issue]: ...
```
Details (exact wording):
- `teacher_overload`: `f"Викладач {name}: {demand} занять, а доступних слотів лише {capacity}"`
- `group_overload`: `f"Група {name}: {demand} занять, а доступних слотів лише {capacity}"`
- `no_room`: `f"{label}: немає аудиторії потрібного типу на {audience} місць (найбільша — {largest})"`; when `largest == 0`: `f"{label}: немає жодної аудиторії потрібного типу"`
- `room_type_overload`: `f"Аудиторії типу «{name}»: потрібно {demand} занять, а місць у розкладі лише {capacity}"`
Overloads are reported only when demand > capacity.

#### T2 — adapter (`api/services/scheduling/django_adapter.py`)

- `build_feasibility_snapshot(semester)`: like `build_snapshot` but `require_slots=False` (no `NoTimeSlots`; zero slots → every entity with demand is overloaded).
- `feasibility_issues(semester, snapshot=None) -> list[dict]`: build the snapshot if not given (`NoStudyPlans` → return `[]`; `InvalidConstraint` propagates as today), load names for the teachers, groups (`group.name`, not `str(group)`), and room types the snapshot refers to in **one query each**, call `check`, return `[i.as_dict() for i in issues]`.

#### T3 — endpoint and generate (`api/views/schedule.py`, `api/services/generator.py`)

- `SemesterViewSet`: `@action(detail=True, methods=["get"]) feasibility` → `{"semester": id, "issues": [...]}`. Public read like other GETs (`IsStaffOrReadOnly` already allows it).
- `ScheduleGenerator.generate`: add `"issues": feasibility_issues(semester, snapshot)` to the response dict, computed from the same `snapshot` after the transaction. Nothing else in the response changes.

#### T4 — tests (`api/tests/test_feasibility.py`, new)

Pure tests with hand-built `Snapshot`s (see `test_scheduling_core.py` for helpers):
1. teacher with 5 lessons and 4 slots → one `teacher_overload` `{demand 5, capacity 4}`; 4 lessons → none.
2. teacher `DayOff` removes a weekday's slots from capacity; a `DayOff` for a different teacher does not.
3. `TimeBlock` removes `(weekday, period)` slots; `MaxDaily` limit 1 with 2 slots on one date → capacity counts 1 for that date.
4. locked placements count in demand (`remaining` 2 + 2 locked vs 3 slots → overload 4 > 3).
5. stream plan counts for each of its groups → `group_overload` for both when over.
6. `no_room`: audience 35, rooms of the type 20 and 32 → `{audience 35, largest 32}`; no rooms of the type → `largest 0` and the second wording; `room_type_id None` with any big-enough room → none; demand 0 → none.
7. `room_type_overload`: 1 room of the type, 3 slots, 4 lessons → warn `{demand 4, capacity 3}`.
8. Ordering: block before warn; codes in the fixed order.
9. Names: provided name used; missing → `№{id}`.
Adapter/API tests (factories from `api/tests/factories.py`):
10. `GET /api/semesters/{id}/feasibility/` anonymous → 200 `{"semester", "issues"}`; a semester whose teacher has more lessons than slots lists `teacher_overload` with the teacher's name; semester without plans → `issues: []`; unknown id → 404.
11. `POST /api/generate-schedule/` (staff) response contains `issues` (list).
12. Query count of the feasibility endpoint does not grow with the number of plans (`assertNumQueries` on 2 vs 6 plans gives the same count).

#### T5 — docs (`CLAUDE.md`, this plan's Status line)

- `CLAUDE.md` «API contract rules»: one bullet: `GET /api/semesters/{id}/feasibility/` → `{semester, issues:[{code, severity, entity:{type,id,name}, detail, numbers}]}`; `block` issues mean generation cannot place everything; the generate response carries the same `issues`.
- Status → «Phases 1–3 implemented on `p0-fixes`».

**Order and commits:** T1 (`feat(scheduling): feasibility check`), T2+T3 (`feat(api): semester feasibility endpoint`), T4 (`test: ...`), T5 (`docs: ...`). T4's pure part can start once T1 exists.

## 6d. Phase 4 — executable tasks (docs only)

Baseline: phase 3 done (`a754f0c`), 156 tests OK. **No code changes in this phase**: only the four files below.

**Verify command** (Git Bash, repo root):
1. `git diff --stat a754f0c..HEAD` lists only `GLOSSARY.md`, `CLAUDE.md`, `README.md`, `docs/plans/0003-p0-access-and-lesson-integrity.md`.
2. `PYTHONUTF8=1 .venv/Scripts/python.exe manage.py test api` → `OK`, 156 tests (unchanged).
3. Every route, field, code and command named in the new text exists: grep each one in `api/` (routes in `api/urls.py` / `@action`s in `api/views/`, codes in `api/services/scheduling/` and `api/exceptions.py`, settings in `config/settings.py`). Report the greps.

**Rules:** docs follow the existing style of each file (GLOSSARY: `**Term**:` line, one-sentence definition, optional `_Avoid_:` line; CLAUDE.md: English, short bullets; README: Ukrainian, numbered steps). Describe what the code does today; no plans or promises. Commit by explicit path, `docs: ...`, **no `Co-Authored-By` or other attribution lines**. Never push. Do not touch `db.sqlite3`, `.env`, `staticfiles/`, any code or test file, any frontend file.

#### T1 — `GLOSSARY.md`: new section `## Checks` at the end

Terms, each defined from the code (`ledger.py` `Violation`, `lesson_rules.py`, `feasibility.py`, `api/permissions.py`):
- **Staff user** — a user with `is_staff`; the only one who may change data through the API; everyone may read. _Avoid_: admin (alone), editor.
- **Conflict** — a violation that makes a placement impossible (teacher, group, stream or room already busy; wrong room type or too small; slot unavailable or in another semester; no free room; locked lesson); always refused. _Avoid_: clash, collision.
- **Constraint violation** — a placement that breaks a semester constraint (day off, time block, daily maximum, chain order, one exam per day); refused unless the staff user confirms it. _Avoid_: soft conflict, warning.
- **Override** — confirming a constraint violation on a manual move (`confirm_constraints`); never applies to conflicts.
- **Slot report** — for one lesson, every available slot of its semester marked free, constraint or conflict, with the reasons and a count per reason; explains why a lesson is unplaced.
- **Feasibility issue** — a reason found before generation why the semester's data cannot be placed in full (a teacher or group with more lessons than usable slots, a study plan no room can hold) or may be hard to place (a room type with fewer room-slots than lessons). _Avoid_: error, validation error.
Add one sentence under **Chain** (existing term, do not change its definition): on a manual move only the follower is checked, and any placed leader lesson that fits the gap satisfies it.

#### T2 — `CLAUDE.md`

- «Run locally»: change the `runserver` and `test` lines to show `$env:PYTHONUTF8 = "1"` set first (PowerShell), and add one bullet: Windows consoles are cp1252, so anything printing Cyrillic (tests, `shell -c`, the generator log) needs `PYTHONUTF8=1` (Git Bash: `PYTHONUTF8=1 .venv/Scripts/python.exe ...`).
- «Layout»: add `feasibility.py` (pre-generation check) and `lesson_rules.py` (checks for one lesson move, slot report) to the `api/services/` line.
- «Auth»: one bullet: the frontend stores the token in `localStorage['schedule.auth']` and sends it on every request; a 401 on an admin page sends the user to `/admin/login/`.
- Do not duplicate the existing «API contract rules» bullets.

#### T3 — `README.md` (Ukrainian)

- Step 2: note that on this project the folder is `.venv` (Windows: `.venv\Scripts\activate`); keep the existing commands.
- Insert step **3.1 «Міграції та користувач»** after step 3: `python manage.py migrate`, then `python manage.py createsuperuser`; one sentence that changing data (адмінка сайту) вимагає входу користувача зі статусом staff, читання розкладу — публічне.
- Step 1.1: one sentence that `.env.example` contains production values; for local work set `DEBUG=True` and `CORS_ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500`.
- Step 4: add that on Windows Cyrillic output needs `set PYTHONUTF8=1` (cmd) before running.

#### T4 — this plan

- Header Status → «Phases 1–4 implemented on `p0-fixes`; not deployed. Deploy runbook in §7.»
- Revision log row: `| 2026-12-06 | a754f0c | Phase 4 docs. |`

**Order and commits:** one commit per task (`docs(glossary): ...`, `docs: ...`, `docs(readme): ...`, `docs(plan): ...`). T1–T3 are independent.

## 7. Deploy runbook (needs the user's go-ahead at each ★)

Checked 2026-12-06 (read-only against production and `origin`):

- **What ships.** Backend `p0-fixes` is 35 commits ahead of `origin/main` (plan 0002 generator core + plan 0003); frontend `p0-fixes` is 23 ahead (plan 0003). `origin/main` has 2 newer commits in each repo (PR #7 `STATIC_ROOT`, PR #11 test checklist removal); both merge into `p0-fixes` **without conflicts** (`git merge-tree`). No new migrations in `api/` since `main`; the only new migration is Django's `authtoken` (one new table, nothing else touched).
- **Production today.** `GET /semesters/` 200, `/auth/login/` and `/feasibility/` 404 (old code). Django's plain 404 page → `DEBUG` is already off. CORS answers `access-control-allow-origin: *` because the old code sets `CORS_ALLOW_ALL_ORIGINS = True`; the new code removes it and trusts only `CORS_ALLOWED_ORIGINS`. Data: 3 semesters (1, 4, **6 «1 семестр 2026 нр», current**), 8 rooms, 29 teachers, 168 plans, 2118 lessons.
- **Production `.env` is unknown from here.** It decides whether the new code starts and whether the site can call the API.

### 7.1 Before (local, Claude)

1. In each repo: `git merge origin/main` into `p0-fixes` (no conflicts expected), rerun the verify commands (backend: tests + `makemigrations --check`; frontend: `version-assets.py --check` + `run-tests.py`), push `p0-fixes`.
2. ★ Open one PR `p0-fixes → main` per repo (opening a PR does not deploy; merging it does). Body: what changes for users (sign-in for the admin, checked moves, feasibility), the runbook link, no attribution lines.

### 7.2 Server preparation (user, SSH `lody@92.113.144.6`, before any merge)

```bash
cd ~/projects/schedule_api
cp db.sqlite3 db.sqlite3.bak-$(date +%F)-pre-0003            # backup
grep -E '^(DEBUG|ALLOWED_HOSTS|FORCE_SCRIPT_NAME|CORS_ALLOWED_ORIGINS|CSRF_TRUSTED_ORIGINS)=' .env
grep -c '^SECRET_KEY=' .env                                   # 1 = set (don't print it)
grep -qE '^SECRET_KEY=(generate-a-new-random-key-here|django-insecure-dev-key)?$' .env && echo "SECRET_KEY is a placeholder"
```

`.env` must have (the new code reads these):

| Key | Value | If wrong after deploy |
|---|---|---|
| `DEBUG` | `False` | — |
| `SECRET_KEY` | long random, not a placeholder (`python3 -c "import secrets; print(secrets.token_urlsafe(50))"`) | unset → API **does not start** (`ImproperlyConfigured`); placeholder → starts but insecure |
| `CORS_ALLOWED_ORIGINS` | `https://schedule.velab.space` | default is localhost → **public page and admin can't load data** |
| `ALLOWED_HOSTS` | `api.velab.space,92.113.144.6` | 400 on every request |
| `FORCE_SCRIPT_NAME` | `/schedule` | broken URLs |
| `CSRF_TRUSTED_ORIGINS` | `https://api.velab.space` | Django `/admin/` login fails |

Changing `SECRET_KEY` only signs out Django `/admin/` sessions; API tokens live in the DB.

Staff user (works on the old code too):
```bash
source venv/bin/activate
python manage.py shell -c "from django.contrib.auth.models import User; print(list(User.objects.filter(is_staff=True).values_list('username', flat=True)))"
python manage.py createsuperuser        # if the list is empty or you want a new one
```

### 7.3 Deploy

1. ★ **Merge the backend PR.** GitHub Actions: `git reset --hard origin/main`, `pip install`, `migrate` (authtoken), `collectstatic`, `systemctl restart schedule`.
2. **Backend smoke (Claude, read-only except one login):**
   - `GET /api/semesters/` → 200 JSON; preflight `OPTIONS /api/rooms/1/` with `Origin: https://schedule.velab.space` → `access-control-allow-origin: https://schedule.velab.space` and `authorization` allowed;
   - anonymous `POST /api/rooms/` with `{}` → **401 JSON** (writes now need a token);
   - `GET /api/semesters/{1,4,6}/feasibility/` → 200; list the issues;
   - user signs in once at `POST /api/auth/login/` (or in the new admin after step 4).
   From here until step 4 the **old** admin cannot save (401); the public page keeps working.
3. **Gate before the frontend.** If semester 6 (current) has `block` issues, the new admin will refuse to generate it (decision 10). ★ Decide: fix the data first, or ship anyway (existing lessons stay; only regeneration is blocked).
4. ★ **Merge the frontend PR** (same hour as step 1). Actions: `git reset --hard`, permissions.
5. **Frontend smoke (Claude + user):** `/admin/` → login page; sign in → back to `/admin/`; schedule: drag shows tints, a refused drop reverts with a reason; semester page shows the preflight; `/` works signed out; no console errors. Asset URLs carry `?v=` hashes, so no cache clearing is needed.

### 7.4 Rollback

- **Frontend:** revert the merge commit on `main` (`git revert -m 1 <merge>`, push → redeploys the old frontend). The old frontend needs the old backend to save (it sends no token).
- **Backend:** revert its merge commit the same way. The `authtoken` table stays and is harmless; no data migration to undo. Restore `db.sqlite3` from the backup only if data was damaged.
- Revert the frontend first if both go back.

### 7.5 Known limits after deploy

- Login throttle (10/min) keys on `X-Forwarded-For` when nginx sends it (DRF default, `NUM_PROXIES` unset); if nginx does not send it, all users share one bucket behind the proxy. Check `proxy_set_header X-Forwarded-For` in the nginx site; setting `NUM_PROXIES = 1` is a follow-up.
- Token in `localStorage` (§8).

## 8. Risks

- Rewriting `fits()` on `violations()` can change generation. Plan 0002's invariant tests and a before/after placed count on both local semesters must match.
- `/lessons/{id}/slots/` rebuilds the snapshot per drag (≈ 1 000 lessons, 362 slots locally). Measure in phase 2; if it is slow, cache the semester ledger per request and subtract the dragged lesson.
- A token in `localStorage` is readable by any script on the page. The admin loads no third-party scripts (only a Google Fonts stylesheet); acceptable for this project, noted in the paper.

## 9. Estimate

4–4½ days of backend work.

## Revision log

| Date | Baseline | Change |
|---|---|---|
| 2026-12-06 | `dac7f5b` | First draft from the coursework gap analysis and a read-only diagnosis of the local DB. |
| 2026-12-06 | `cd759e2` | §6c phase 3 executable tasks (feasibility). |
| 2026-12-06 | a754f0c | Phase 4 docs. |
| 2026-12-06 | `cb5a932` | §7 replaced by the deploy runbook (production checked read-only). |
