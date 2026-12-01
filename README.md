# FlowCI Task Agent

Локальный агент задач на Python 3.11+. Задачи хранятся в Vikunja, база знаний в BookStack, журнал агента в `data/flowci.db`. Работать можно из браузера и CLI. Telegram-бот подключается по настройке.

## Что нужно заранее

- Python 3.11 или новее. На этой машине подходит установленный `python` (3.12 предпочтителен, если он есть).
- Vikunja на `http://127.0.0.1:3456`, проект с названием ровно `FlowCI`.
- Метки статуса: `Нужно сделать`, `В работе`, `Заблокировано`, `Завершено`.
- Метки плана: `Сегодня`, `Завтра`, `Неделя`, `Позже`.
- Файл `.env` в корне репозитория. Образец имён — `.env.example`. Значения секретов в репозиторий не класть и не печатать.

Срок задачи — это `due_date`. Метка плана его не заменяет. Показ плана срок не меняет. «Завершено» и удаление возможны только после кнопки в Telegram или флага `--confirm` в CLI. Коммит и резюме сессии задачу не закрывают.

## Переменные

Для задач, приёма событий Cursor и обработки поручений задайте соответствующие ключи:

- `ROUTERAI_API_KEY`
- `VIKUNJA_TOKEN`
- `FLOWCI_INGEST_TOKEN`

`FLOWCI_WEB_PASSWORD` включает веб-интерфейс. `TG_BOT_TOKEN` включает Telegram-бота и доставку напоминаний. Если нужен только браузер, оставьте `TG_BOT_TOKEN` пустым.

Остальные имеют значения по умолчанию, их можно переопределить:

- `ROUTERAI_BASE_URL` — `https://routerai.ru/api/v1`
- `ROUTERAI_CHAT_MODEL` — `openai/gpt-6.1-sol`
- `ROUTERAI_STT_MODEL` — `openai/whisper-1`
- `TG_ALLOWED_USER_IDS` — пусто, тогда первый `/start` записывает владельца в `data/flowci.db`
- `VIKUNJA_URL` — `http://127.0.0.1:3456`
- `VIKUNJA_PROJECT_ID` — пусто, тогда ищется проект `FlowCI`
- `FLOWCI_INGEST_HOST` — в конфигурации есть, сервер всё равно слушает только `127.0.0.1`
- `FLOWCI_INGEST_PORT` — `8787`
- `FLOWCI_TIMEZONE` — `Europe/Moscow`
- `FLOWCI_MORNING_HOUR` — `9`
- `FLOWCI_DATA_DIR` — `data`

## Установка

Для Linux используйте [инструкцию по установке со службами systemd](deploy/linux/README.md).

Из корня репозитория:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:PYTHONPATH = "src"
```

## Запуск

Служба FlowCI:

```powershell
$env:PYTHONPATH = "src"
python -m flowci
```

Тот же агент из консоли:

```powershell
$env:PYTHONPATH = "src"
python -m flowci.cli "что мне сегодня делать"
python -m flowci.cli "закрой задачу 12" --confirm
```

Если Telegram подключён, первый `/start` от владельца включает бота при пустом `TG_ALLOWED_USER_IDS`. Голосовое сообщение сохраняется в `data/artifacts/` и расшифровывается моделью `ROUTERAI_STT_MODEL` на русском языке. Текст расшифровки и путь к файлу попадают в комментарий задачи.

Утреннее сообщение одно, в час `FLOWCI_MORNING_HOUR` по `FLOWCI_TIMEZONE`. Другие напоминания — только если их попросили.

## Веб-интерфейс

Установите `FLOWCI_WEB_PASSWORD` в `.env`, запустите службу и откройте [http://127.0.0.1:8787/](http://127.0.0.1:8787/). Для входа используйте имя `flowci` и заданный пароль. На удалённом сервере подключайтесь через [SSH-туннель](deploy/linux/README.md#4-проверьте-запуск).

- **Задачи** — поиск, фильтр по статусу, создание, редактирование названия и срока, смена статуса. Для завершения есть отдельная кнопка. Срок вводится в часовом поясе `FLOWCI_TIMEZONE`.
- **База знаний** — поиск и чтение страниц настроенной книги BookStack. На странице есть постоянная ссылка на оригинал.

Веб-интерфейс использует одну учётную запись оператора и проект из `VIKUNJA_PROJECT_ID` или проект `FlowCI` по умолчанию. Веб-формы отправляют указанные пользователем поля напрямую в Vikunja. Для них достаточно `VIKUNJA_TOKEN`, ключ RouterAI нужен для обработки поручений на естественном языке.

## Ingest

`POST http://127.0.0.1:8787/v1/events`

Заголовок: `Authorization: Bearer <FLOWCI_INGEST_TOKEN>`

Поля тела: `source`, `session_id`, `timestamp`, `project`, `task_hint`, `facts`, `artifacts`, `next_step`, `confidence`, `deduplication_key`.

Повтор с тем же `deduplication_key` вторую задачу не создаёт. Проверка без секретов: `GET http://127.0.0.1:8787/health`.

## Cursor

Навык `.cursor/skills/task-sync/SKILL.md` просит записать `.flowci/session.json` перед концом сессии. Хук `stop` в `.cursor/hooks.json` читает заметку и `git status`, отправляет событие на ingest и при любой ошибке отпускает агента. Для хука `python` должен быть в `PATH`.

## BookStack

Подключите [установленный экземпляр BookStack](https://www.bookstackapp.com/docs/admin/installation/) по его базовому URL без `/api`.

1. Создайте отдельного пользователя BookStack с правом `Access System API` и правом чтения выбранной книги. Выпустите для него [API-токен](https://demo.bookstackapp.com/api/docs#authentication).
2. Заполните в `.env` переменные `BOOKSTACK_URL`, `BOOKSTACK_BOOK_ID`, `BOOKSTACK_TOKEN_ID` и `BOOKSTACK_TOKEN_SECRET`. ID книги можно получить из `GET /api/books`.
3. Перезапустите FlowCI и откройте раздел «База знаний». Поиск возвращает до пяти совпадений. Откройте результат, чтобы прочитать страницу или перейти в BookStack.

## Тесты

Юнит-тесты с подставными Vikunja и моделью:

```powershell
pytest
```

Живой Vikunja, Telegram и RouterAI этими тестами не вызываются.

## Дальнейшая доработка

В [ТЗ](features/feature_flowci_agent_platform.md) описаны следующие этапы интеграции BookStack: публикация и обновление страниц, связи с задачами и восстановление после частичных сбоев. Переход на DeepSeek Harness и согласованный Kanban также входят в целевую версию.

Redmine, обязательный Docker, несколько IDE, Symphony, сложная ролевая модель и отдельный админ-интерфейс остаются за рамками этой доработки.

## Состав публичного репозитория

Репозиторий содержит исходники, тесты, документацию и тексты ревью. Файл `.env`, локальные базы, служебные журналы и сырые архивы доказательств ревью (`reviews/evidence/`, `reviews/*-evidence/`) остаются локально и не публикуются. Ссылки из ревью на такие архивы доступны только в исходном рабочем каталоге. Для настройки используйте `.env.example` со своими значениями.
