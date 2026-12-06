# schedule_backend

Django + Django REST Framework API for the schedule system. The frontend lives in the sibling repo `../schedule_frontend` (see `../CLAUDE.md` for how the two fit together).

## Run locally (Windows)

The virtualenv is `.venv` (Python 3.14), not `venv` as the README says.

```powershell
$env:PYTHONUTF8 = "1"
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py test api
```

- API root: `http://127.0.0.1:8000/api/`; Django admin: `/admin/`.
- Settings come from `.env` (loaded by `python-dotenv`); `.env.example` holds the **production** values, so don't copy it as-is for local work.
- Database: SQLite `db.sqlite3` (git-ignored). Back it up before migrations or destructive commands, e.g. `db.sqlite3.bak-<date>-<reason>`.
- Windows consoles are cp1252, so anything printing Cyrillic (tests, `shell -c`, the generator log) needs `PYTHONUTF8=1`; in Git Bash use `PYTHONUTF8=1 .venv/Scripts/python.exe ...`.
- Management commands in `api/management/commands/`.
  - `seed_demo`: reproducible demo dataset. Flags `--size small|medium|large`, `--seed` (default 1), `--reset`, `--generate`. `--reset` deletes only rows whose name starts with «Демо» — plans, constraints, semesters, streams, groups, teachers, subjects, rooms, room types, class types.
  - `check_constraints`: read-only; lists constraints the generator would refuse, exit code 1.
  - `fix_timeslots`, `inspect_db`: slot repair and DB inspection helpers.
  - Legacy: `populate_db`, `populate_exams` rely on hard-coded ids and prompts; use `seed_demo` instead.

## Auth

- Writes need a staff user's token, sent as `Authorization: Token <key>`; reads are public (`IsStaffOrReadOnly`, `api/permissions.py`).
- Login: `POST /api/auth/login/` (`{username, password}` → token + user); also `/api/auth/logout/` and `/api/auth/me/`.
- Local staff user: `.venv\Scripts\python.exe manage.py createsuperuser`; run `manage.py migrate` once for the `authtoken` table.
- Local `.env` must set `DEBUG=True` and `CORS_ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500` (`DEBUG=False` with the placeholder `SECRET_KEY` now raises `ImproperlyConfigured` at startup).
- The frontend stores the token in `localStorage['schedule.auth']` and sends it on every request; a 401 on an admin page sends the user to `/admin/login/`.

## Layout

- `config/`: settings, root URLs (`/admin/`, `/api/`).
- `api/models|serializers|views/`: split by domain (groups, rooms, schedule, study_plans, subjects, teachers).
- `api/urls.py`: DRF router. Route names are snake_case (`room_types`, `study_plans`, `class_types`, `semester_constraints`); `class-types` is kept only as a legacy alias. Keep new routes snake_case to match what the frontend calls.
- `api/filters.py`: django-filter `FilterSet`s (e.g. `LessonFilter`).
- `api/services/`: schedule generator entry point (`generator.py`) and the pure placement core in `scheduling/` (`snapshot.py`, `ledger.py`, `placement.py`) with its Django adapter; `scheduling/feasibility.py` (pre-generation check), `scheduling/lesson_rules.py` (checks for one lesson move, slot report).
- `api/tests/`: `APITestCase` suite with factories in `factories.py`; run `manage.py test api`.
- `api/exceptions.py`: DRF exception handler (adds `code` to error bodies, protected deletes → 409).

## API contract rules

The frontend (`../schedule_frontend/assets/js/api.js`) depends on this API. Changes should **add** fields, routes or filters; never rename or remove anything the frontend uses without changing the frontend in the same piece of work. Errors must be JSON (DRF style `{"detail": ...}`), never Django's HTML error page: the frontend treats an HTML response as a broken route.

- Lesson writes are checked against the same occupancy ledger the generator uses. Conflicts → 409 `lesson_conflict`; constraint violations → 409 `constraint_violation`. Both bodies carry `violations: [{code, level, detail}]` (`detail` in Ukrainian).
- `GET /api/semesters/{id}/feasibility/` → `{semester, issues: [{code, severity, entity: {type, id, name}, detail, numbers}]}`. `block` issues mean generation cannot place everything; the generate response carries the same `issues` (plan 0003).
- `confirm_constraints: true` in the body overrides constraint-level violations only; conflicts are always refused.
- `GET /api/lessons/{id}/slots/` returns per-slot `status`/`room`/`codes` and a `summary` count map (why a lesson is unplaced).
- Semester writes with an invalid calendar → 400 `invalid_calendar` with `errors: [{field, detail}]` (detail in Ukrainian). The four calendar keys: `dates_excluded` / `dates_included` are lists of `YYYY-MM-DD` inside the semester (no slots on a holiday; slots on a listed weekend day, which keeps its real weekday); `day_time_excluded` is `{"Monday": [4]}` (periods 1-based, blocked every such weekday); `date_time_excluded` is `{"2026-03-09": [3, 4]}` (blocked on that date only). A date in both lists, an unknown weekday, a period outside `1..len(time_schedule)`, a date outside the semester, a malformed date or a `time_schedule` row with `end <= start` is invalid. Blocked slots are kept with `is_available=false`.
- Constraint writes are parsed with the same rules as generation → 400 `invalid_constraint` (same `detail`). Validation runs for active and inactive constraints alike; an unfinished chain (no plans chosen yet) passes.
- `study_plan` cannot change on update (400). `time_slot: null` unplaces the lesson and clears the room. A locked lesson must be unlocked before it can be moved (409 `lesson_locked`).

## Git and deploy

- **A push to `main` deploys to production** (`.github/workflows/deploy.yml`: SSH, `git reset --hard`, `migrate`, restart). Work on a branch; never push or merge to `main` without the user's explicit go-ahead.
- Commit style: conventional commits (`feat(scope): ...`, `fix: ...`, `docs(plan): ...`).

## Plans

Plans live in `docs/plans/NNNN-short-name.md` (numbered per repo). Each one has a header table (Status, Repo/branch, Source, Scope). Keep the Status line current as phases land. A plan driven by frontend work links to the frontend plan it comes from.

## What goes into git

Only the app (`api/`, `config/`, `manage.py`, `requirements.txt`), deploy files, `.env.example` and project docs (`docs/`, `README.md`, `GLOSSARY.md`, `CLAUDE.md`). Virtualenvs, `.env`, databases and their backups, tool configs (`.claude/`) and one-off scripts stay local; `.gitignore` covers them. Before committing, check `git status` for files that don't belong.
