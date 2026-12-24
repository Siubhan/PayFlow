# Локальный запуск

Python 3.12 и PostgreSQL 16+ либо Docker Compose. Интерфейс работает на [http://127.0.0.1:8804](http://127.0.0.1:8804). Провайдер доступен на 8805; это симулятор, никаких реальных платёжных реквизитов не требуется.

## Windows без Docker

В PowerShell из корня репозитория выполняются по очереди:

```powershell
py -3.12 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python.exe scripts/run_local.py --pg-bin 'C:\Program Files\PostgreSQL\16\bin'
```

Укажите фактический путь к PostgreSQL, если установка на другом диске. Скрипт создаёт два **отдельных** кластера под `%LOCALAPPDATA%\PayFlow`, порты 55481 и 55482. Системные службы и существующие БД не изменяются; данные сохраняются между запусками. Проверяется владелец каталога и фактический data_directory. Пароль тестовых учётных записей генерируется при первом запуске и выводится в локальном терминале. Аккаунты: `merchant-a`, `merchant-b`, `finance`. Для остановки Ctrl+C; повторный запуск применяет только новые миграции.

Linux: `python3.12 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, `.venv/bin/python scripts/run_local.py --pg-bin /usr/lib/postgresql/16/bin`. Локальный корень по умолчанию `~/.local/share/PayFlow`. Дополнительные флаги `--data-dir`, `--gateway-db-port`, `--provider-db-port`, `--gateway-port`, `--provider-port` для изоляции.

## Docker Compose

```bash
python scripts/init_env.py
docker compose up --build -d
docker compose ps
```

Пароль в файле `.env` (PAYFLOW_DEMO_PASSWORD). `docker compose down` останавливает контейнеры, сохранённые volumes остаются. Не используйте down -v для обычного обновления.

## Приёмка

1. Войти merchant-a, создать ORD-101, 1000 RUB.
2. Авторизовать тестовым токеном; увидеть AUTHORIZED.
3. Списать 800 RUB; выбрать сценарий «Потеря ответа», дождаться подтверждения.
4. Вернуть два раза по 200 RUB, один раз со сценарием повтора webhook. Увидеть подтверждённый возврат 400 RUB, нетто 400 RUB; в журнале три записи, по две проводки.
5. Выйти, войти finance; загрузить реестр симулятора, сверить. Для чистого запуска ожидаются три совпадения. Изменить сумму одной строки CSV и импортировать новую версию; расхождение появляется без изменения журнала.
6. Войти merchant-b: платежи первого магазина недоступны.

## Тесты

Для pytest задайте `PAYFLOW_TEST_GATEWAY_DSN` и `PAYFLOW_TEST_PROVIDER_DSN` на выделенные тестовые БД PostgreSQL; тест создаёт случайные схемы и удаляет только их. Не используйте рабочие базы. Установите requirements-dev.txt, затем `python -m pytest -q`. Браузерная проверка: `python -m playwright install chromium`, затем при запущенном чистом локальном экземпляре задайте `PAYFLOW_DEMO_PASSWORD` из собственного конфига и выполните `python scripts/browser_smoke.py`. При другом web-порте задайте PAYFLOW_BROWSER_URL.

Веб-приложения предназначены для loopback; публикация наружу потребует отдельной архитектуры TLS, аутентификации, конфигурации реального провайдера и безопасного управления секретами.
