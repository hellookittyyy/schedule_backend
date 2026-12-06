## Покрокова інструкція із запуску

### 1. Клонування проєкту
```bash
git clone https://github.com/hellookittyyy/schedule_backend.git
cd schedule_backend
```

### 1.1 Створення env файлу
```
Створіть файл .env скопіювавши .env.example та змінивши налаштування на локальні.
```

Файл `.env.example` містить продакшн-значення, тому для локальної роботи обов'язково встановіть `DEBUG=True` і `CORS_ALLOWED_ORIGINS=http://localhost:5500,http://127.0.0.1:5500`.

### 2. Налаштування віртуального середовища (venv)

> У цьому проєкті папка середовища — `.venv`, активація на Windows: `.venv\Scripts\activate` (у командах нижче використовується `venv`).

**Для Windows:**

```bash
python -m venv venv
venv\Scripts\activate.bat
```

**Для macOS / Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Встановлення залежностей

Перед встановленням бібліотек переконайтеся, що віртуальне середовище активоване (у терміналі з'явиться префікс `(venv)`)

```bash
pip install -r requirements.txt
```

### 3.1. Міграції та користувач

```bash
python manage.py migrate
python manage.py createsuperuser
```

Зміна даних в адмінці сайту вимагає входу користувача зі статусом staff, а читання розкладу — публічне.

### 4. Запуск додатка

**Для Windows (cmd):** для коректного виводу кирилиці виконайте перед запуском:

```bash
set PYTHONUTF8=1
```

```bash
python manage.py runserver
```

---

### По замовчуванню, додаток буде запущений на http://127.0.0.1:8000.

### Для графічного відображення необхідне також клонування та запуск репозиторію schedule_frontend

# Deploy test