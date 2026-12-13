# Веб-система генерації та оптимізації розкладу занять

Серверна частина: REST API, яке зберігає дані для планування, автоматично складає розклад університету й покращує його табу-пошуком.

Клієнтська частина: [schedule_frontend](https://github.com/hellookittyyy/schedule_frontend).

## Автор

- **ПІБ**: Шаповалова Катерина
- **Група**: ФеІ-32
- **Керівник**: Гусак О. В., асистент
- **Рік виконання**: 2026

## Загальна інформація

- **Тип проєкту**: вебзастосунок (REST API)
- **Мова програмування**: Python
- **Фреймворки та бібліотеки**: Django, Django REST Framework, django-filter, django-cors-headers
- **База даних**: SQLite
- **Розгортання**: GitHub Actions, Gunicorn
- **Робоча версія**: [schedule.velab.space](https://schedule.velab.space)

## Опис функціоналу

- Облік груп, потоків, викладачів, аудиторій, предметів, семестрів і навчальних планів.
- Обмеження: вихідні дні, заблоковані та небажані пари, максимум занять на день, послідовність занять.
- Перевірка даних семестру перед генерацією.
- Генерація розкладу у фоні у двох режимах: жадібний алгоритм (`greedy`) або жадібний алгоритм з оптимізацією табу-пошуком (`optimise`).
- Ручне перенесення занять із перевіркою конфліктів та обмежень.
- Версії розкладу: збереження, порівняння, відновлення, публікація.
- Ролі адміністратора й викладача, вхід за токеном.
- Публічний перегляд опублікованого розкладу та підписка у форматі iCalendar.

## Опис основних файлів

| Файл / каталог | Призначення |
|---|---|
| `manage.py` | Точка входу для команд Django |
| `config/settings.py` | Налаштування проєкту, читання `.env` |
| `api/urls.py` | Маршрути REST API |
| `api/models/` | Моделі бази даних |
| `api/serializers/` | Перетворення та валідація даних API |
| `api/views/` | Обробники запитів |
| `api/permissions.py`, `api/roles.py` | Права доступу та ролі |
| `api/services/generator.py` | Генерація: перевірка, розміщення, збереження |
| `api/services/generation_runs.py` | Фонове виконання генерації |
| `api/services/scheduling/placement.py` | Жадібне розміщення занять |
| `api/services/scheduling/tabu.py` | Оптимізація табу-пошуком |
| `api/services/scheduling/penalty.py` | Функція штрафу (оцінка якості розкладу) |
| `api/services/versions.py` | Версії розкладу та публікація |
| `api/services/ical.py` | Формування календаря iCalendar |
| `api/management/commands/` | Службові команди: демо-дані, експеримент, резервна копія |
| `api/tests/` | Автоматизовані тести |

## Як запустити проєкт з нуля

### 1. Встановлення інструментів

- Python 3.14
- Git

### 2. Клонування репозиторіїв

```bash
git clone https://github.com/hellookittyyy/schedule_backend.git
git clone https://github.com/hellookittyyy/schedule_frontend.git
cd schedule_backend
```

### 3. Встановлення залежностей

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 4. Створення файлу `.env`

Створіть у корені `schedule_backend` файл `.env`:

```
DEBUG=True
SECRET_KEY=local-dev-key
ALLOWED_HOSTS=127.0.0.1,localhost
CORS_ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500
```

Файл `.env.example` містить приклад налаштувань для сервера, а не для локального запуску.

### 5. Підготовка бази даних

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_demo --size small
```

Остання команда необов'язкова: вона створює демонстраційний семестр (6 груп, 8 викладачів, 56 навчальних планів).

### 6. Запуск

Сервер API, `http://127.0.0.1:8000/api/`:

```bash
python manage.py runserver
```

Клієнтська частина, `http://localhost:5500/` (в окремому терміналі, з каталогу `schedule_frontend`):

```bash
python scripts/dev-server.py
```

### 7. Тести

```bash
python manage.py test api
```

## Запуск через Docker

Знадобляться Git і Docker з Docker Compose (у Windows та macOS — Docker Desktop).

```bash
git clone https://github.com/hellookittyyy/schedule_backend.git
git clone https://github.com/hellookittyyy/schedule_frontend.git
cd schedule_backend
```

Обидва репозиторії мають лежати поруч; якщо фронтенд лежить в іншому місці, вкажіть його шлях у змінній `FRONTEND_DIR`.

Запуск збирання та старт контейнерів у фоновому режимі:

```bash
docker compose up --build --detach
```

Після старту доступні `http://127.0.0.1:8000/api/` (API) і `http://localhost:5500/` (клієнт).

Створення адміністратора та демонстраційних даних:

```bash
docker compose exec backend python manage.py createsuperuser
docker compose exec backend python manage.py seed_demo --size small
```

Перша команда створює обліковий запис адміністратора, друга — демонстраційний семестр із тестовими даними.

Зупинка:

```bash
docker compose down
```

Команда `docker compose down --volumes` додатково видаляє том з базою даних, тобто всі дані.

## API приклади

Базова адреса: `http://127.0.0.1:8000/api`. Більшість даних доступна для читання без входу. Для змін потрібен заголовок `Authorization: Token <token>` адміністратора; викладач може змінювати лише власні обмеження щодо часу.

### Авторизація

**POST /auth/login/**

```json
{
  "username": "admin",
  "password": "your-password"
}
```

Відповідь:

```json
{
  "token": "b08eab85f73a...",
  "user": {
    "id": 1,
    "username": "admin",
    "is_staff": true,
    "role": "admin",
    "teacher_id": null,
    "teacher_name": null
  }
}
```

**GET /auth/me/**: поточний користувач.

**POST /auth/logout/**: завершення сесії.

### Генерація розкладу

**POST /generation_runs/**

```json
{
  "semester_id": 1,
  "mode": "optimise",
  "seed": 1,
  "time_budget": 10
}
```

`time_budget` задає час оптимізації в секундах (до 60). Сервер відповідає `202 Accepted` і виконує генерацію у фоні.

**GET /generation_runs/{id}/**: стан (`queued`, `running`, `done`, `failed`), прогрес і результат.

### Заняття

**GET /lessons/?for_group=1&date_from=2027-02-01&date_to=2027-02-07**

Заняття групи за період, включно із заняттями її потоків. Без прав адміністратора повертається лише опублікований розклад.

**PATCH /lessons/{id}/**

```json
{
  "time_slot": 15,
  "room": 2
}
```

Якщо перенесення неможливе, сервер повертає `409 Conflict` з переліком причин:

```json
{
  "detail": "Аудиторія в цей час зайнята: ...",
  "code": "lesson_conflict",
  "violations": [
    {
      "code": "room_busy",
      "level": "conflict",
      "detail": "Аудиторія в цей час зайнята: ..."
    }
  ]
}
```

### Версії та календар

| Запит | Призначення |
|---|---|
| `GET /schedule_versions/?semester=1` | Список версій семестру |
| `POST /schedule_versions/{id}/publish/` | Опублікувати версію |
| `POST /schedule_versions/{id}/restore/` | Відновити версію |
| `GET /schedule_versions/{id}/compare/?with={id}` | Порівняти дві версії |
| `GET /ical/group/{id}.ics` | Календар групи |
| `GET /ical/teacher/{id}.ics` | Календар викладача |

### Довідники

Ресурси `groups`, `streams`, `subjects`, `teachers`, `rooms`, `room_types`, `semesters`, `timeslots`, `class_types`, `study_plans` і `semester_constraints` підтримують стандартні операції: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`.

## Інструкція для користувача

1. Увійдіть на `http://localhost:5500/admin/` з обліковим записом, створеним командою `createsuperuser`.
2. Відкрийте семестр і зробіть його поточним.
3. За потреби змініть довідники, навчальні плани та обмеження.
4. Перевірте результат передперевірки й запустіть генерацію.
5. Опублікуйте версію розкладу на сторінці семестру. Після цього розклад видно на публічній сторінці.

Детальний опис сторінок наведено в README [клієнтської частини](https://github.com/hellookittyyy/schedule_frontend).

## Приклади / скриншоти

Скриншоти інтерфейсу наведено в README [клієнтської частини](https://github.com/hellookittyyy/schedule_frontend#приклади--скриншоти).

## Проблеми і рішення

| Проблема | Рішення |
|---|---|
| `SECRET_KEY must be set when DEBUG is False` | Створити `.env` з `DEBUG=True` та `SECRET_KEY` |
| `no such table` | Виконати `python manage.py migrate` |
| Помилка CORS у браузері | Додати адресу клієнтської частини до `CORS_ALLOWED_ORIGINS` |
| Помилка кодування кирилиці в терміналі Windows | Перед запуском виконати `$env:PYTHONUTF8=1` (PowerShell) або `set PYTHONUTF8=1` (cmd) |
| Публічний розклад порожній | Опублікувати версію розкладу та вибрати тиждень у межах семестру |
| `Демо-дані вже є` | Додати до команди `seed_demo` параметр `--reset` |
| `409`, код `generation_running` | Дочекатися завершення поточної генерації |

## Використані джерела

- [Django documentation](https://docs.djangoproject.com/en/stable/)
- [Django REST framework](https://www.django-rest-framework.org/)
- [SQLite documentation](https://sqlite.org/docs.html)
- [GitHub Actions documentation](https://docs.github.com/en/actions)
- [RFC 5545: iCalendar](https://www.rfc-editor.org/rfc/rfc5545)
- Glover F. Tabu Search – Part I // ORSA Journal on Computing. 1989. Vol. 1, No. 3. P. 190–206.
- Schaerf A. A Survey of Automated Timetabling // Artificial Intelligence Review. 1999. Vol. 13, No. 2. P. 87–127.
