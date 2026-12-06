# 0003 — P0: access control, checked lesson edits, unplaced-lesson diagnostics

| | |
|---|---|
| Status | Phase 1 implemented on `p0-fixes`. |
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

## 7. Deploy order (needs the user's go-ahead)

Production is old (plan 0001 scope) and will get plans 0001–0003 at once. Order: create the production superuser and set `.env` (`DEBUG=False`, real `SECRET_KEY`, `CORS_ALLOWED_ORIGINS=https://schedule.velab.space`) → merge backend → merge frontend the same hour. Between the two merges the old production admin cannot save (401); the public page keeps working.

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
