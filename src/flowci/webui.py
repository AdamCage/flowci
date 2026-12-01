"""Loopback workspace for Vikunja tasks and BookStack pages."""

from __future__ import annotations

import hmac
import json
import re
from datetime import datetime
from hashlib import sha256
from html import escape
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

from aiohttp import BasicAuth, web

from flowci.bookstack import BookStack, BookStackError
from flowci.config import Settings, resolve_timezone
from flowci.formatting import STATUS_DONE, STATUS_LABELS, STATUS_TODO, parse_dt, strip_tags, to_utc_iso
from flowci.store import Store
from flowci.vikunja import Task, VikunjaClient, VikunjaError

_STATUS_KEYS = dict(zip(STATUS_LABELS, ("todo", "doing", "blocked", "done"), strict=True))
_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
           "июля", "августа", "сентября", "октября", "ноября", "декабря")
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
_VIKUNJA_ERROR = "Не удалось получить данные Vikunja. Повторите попытку или проверьте подключение."


class FlowCIWeb:
    def __init__(self, settings: Settings, vikunja: VikunjaClient, store: Store, bookstack: BookStack | None) -> None:
        self._password = settings.flowci_web_password.encode()
        self._csrf = hmac.new(self._password, b"flowci-web-form", sha256).hexdigest()
        self._zone = resolve_timezone(settings.flowci_timezone)
        self._timezone_name = settings.flowci_timezone
        self._vikunja = vikunja
        self._store = store
        self._bookstack = bookstack

    def register(self, app: web.Application) -> None:
        app.middlewares.append(self._access)
        app.router.add_get("/", self._home)
        app.router.add_get("/assets/flowci.css", self._css)
        app.router.add_get(r"/assets/{font:manrope-(latin|cyrillic)\.woff2}", self._font)
        app.router.add_get("/tasks", self._tasks)
        app.router.add_get("/tasks/new", self._new_task)
        app.router.add_post("/tasks/new", self._create_task)
        app.router.add_get(r"/tasks/{task_id:[0-9]+}", self._task)
        app.router.add_post(r"/tasks/{task_id:[0-9]+}", self._update_task)
        app.router.add_get("/knowledge", self._knowledge)
        app.router.add_get(r"/knowledge/{page_id:[0-9]+}", self._knowledge_page)

    @web.middleware
    async def _access(self, request: web.Request, handler):
        path = request.path
        if path not in {"/", "/tasks", "/knowledge"} and not path.startswith(("/tasks/", "/knowledge/")):
            return await handler(request)
        if request.host.partition(":")[0].lower() not in {"127.0.0.1", "localhost"}:
            raise web.HTTPForbidden()
        try:
            identity = BasicAuth.decode(request.headers.get("Authorization", ""), encoding="utf-8")
        except ValueError:
            identity = None
        if identity is None or identity.login != "flowci" or not hmac.compare_digest(self._password, identity.password.encode()):
            raise web.HTTPUnauthorized(headers={
                "WWW-Authenticate": 'Basic realm="FlowCI", charset="UTF-8"',
                "Cache-Control": "no-store",
            })
        if request.method == "POST":
            data = await request.post()
            if not hmac.compare_digest(self._csrf.encode(), str(data.get("csrf", "")).encode()):
                raise web.HTTPForbidden()
        try:
            return await handler(request)
        except VikunjaError:
            return _layout("tasks", "Задачи", _message(_VIKUNJA_ERROR, error=True), status=502)
        except BookStackError as exc:
            return _layout("knowledge", "База знаний", _message(str(exc), error=True), status=502)

    async def _home(self, request: web.Request) -> web.Response:
        raise web.HTTPSeeOther("/tasks")

    async def _css(self, request: web.Request) -> web.Response:
        return web.FileResponse(Path(__file__).with_name("webui.css"))

    async def _font(self, request: web.Request) -> web.Response:
        return web.FileResponse(Path(__file__).with_name("fonts") / request.match_info["font"])

    async def _tasks(self, request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()[:250]
        state = request.query.get("state", "")
        tasks = [
            task for task in await self._vikunja.list_tasks()
            if (not state or _STATUS_KEYS[_status(task)] == state) and (not query or query.casefold() in task.title.casefold())
        ]
        filters = [("", "Все задачи"), *((key, title) for title, key in _STATUS_KEYS.items())]
        options = "".join(_option(key, label, state) for key, label in filters)
        form = f'''<form class="search task-filter" method="get" action="/tasks">
          <label>Поиск по названию<input type="search" name="q" value="{escape(query)}" maxlength="250"></label>
          <label>Статус<select name="state">{options}</select></label>
          <button class="button secondary">Применить</button>
        </form>'''
        rows = []
        for task in tasks:
            status = _status(task)
            due = self._due_caption(task)
            link = _query(f"/tasks/{task.id}", q=query, state=state)
            rows.append(f'''<li class="task-row">
              <a class="row-title" href="{escape(link)}"><span class="task-id">#{task.id}</span>{escape(task.title)}</a>
              <span class="status {_STATUS_KEYS[status]}">{escape(status)}</span>
              <span class="due">{due}</span>
            </li>''')
        if rows:
            content = '''<div class="list-heading" aria-hidden="true"><span>Название</span><span>Статус</span><span>Срок</span></div>'''
            content += f'<ul class="task-list" aria-label="Список задач">{"".join(rows)}</ul>'
        elif query or state:
            content = '<p class="empty">Задач с такими фильтрами нет. <a href="/tasks">Сбросить фильтры</a></p>'
        else:
            content = '<p class="empty">Задач пока нет. Создайте первую задачу.</p>'
        return _layout("tasks", "Задачи", form + content, action='<a class="button" href="/tasks/new">Новая задача</a>')

    async def _new_task(self, request: web.Request) -> web.Response:
        return self._task_form(None, key=uuid4().hex)

    async def _task(self, request: web.Request) -> web.Response:
        task = await self._find_task(request)
        if task is None:
            return _missing("tasks", "Задача недоступна.")
        return self._task_form(task, q=request.query.get("q", ""), state=request.query.get("state", ""),
                               notice=request.query.get("notice", ""))

    async def _find_task(self, request: web.Request) -> Task | None:
        task_id = request.match_info["task_id"]
        return await self._vikunja.get_project_task(int(task_id)) if len(task_id) <= 10 else None

    async def _create_task(self, request: web.Request) -> web.Response:
        data = await request.post()
        title, due, error = self._task_input(data)
        key = str(data.get("key", ""))
        if re.fullmatch(r"[0-9a-f]{32}", key) is None:
            raise web.HTTPBadRequest()
        if error:
            return self._task_form(None, key=key, submitted=data, error=error)
        meta_key = f"web-create:{key}"
        marker = f"flowci-event:web-{key}"
        if not self._store.claim_meta(meta_key):
            task_id = self._store.get_meta(meta_key)
            if task_id:
                raise web.HTTPSeeOther(f"/tasks/{task_id}")
            saved = await self._vikunja.find_task_by_marker(marker)
            if saved is not None:
                self._store.set_meta(meta_key, str(saved.id))
                raise web.HTTPSeeOther(f"/tasks/{saved.id}")
            return _layout("tasks", "Создание задачи", _message(
                "Эта форма уже отправлена. Проверьте список задач перед созданием новой.", error=True,
            ), status=409, back=("/tasks", "К задачам"))

        def remember(task: Task) -> None:
            self._store.set_meta(meta_key, str(task.id))
            self._store.audit("web", "create", task.id, "Задача создана")

        try:
            task = await self._vikunja.create_task(title=title, description="", due_date=due, labels=[STATUS_TODO],
                                                   on_created=remember, event_marker=marker)
        except VikunjaError:
            saved_id = self._store.get_meta(meta_key)
            if saved_id:
                raise web.HTTPSeeOther(f"/tasks/{saved_id}?notice=partial") from None
            return _layout("tasks", "Создание задачи", _message(
                "Vikunja не подтвердила создание. Проверьте список задач перед повторной попыткой.", error=True,
            ), status=502, back=("/tasks", "К задачам"))
        raise web.HTTPSeeOther(f"/tasks/{task.id}?notice=created")

    async def _update_task(self, request: web.Request) -> web.Response:
        task = await self._find_task(request)
        if task is None:
            return _missing("tasks", "Задача недоступна.")
        data = await request.post()
        q, state = str(data.get("q", ""))[:250], str(data.get("state", ""))[:20]
        if data.get("revision") != _revision(task):
            return self._task_form(task, q=q, state=state, status=409,
                                   error="Карточка изменилась. Проверьте последние значения перед сохранением.")
        title, due, error = self._task_input(data)
        old_status = _status(task)
        status = STATUS_DONE if data.get("intent") == "complete" else str(data.get("status", ""))
        if status not in STATUS_LABELS or (status == STATUS_DONE and old_status != STATUS_DONE and data.get("intent") != "complete"):
            error = "Выберите доступный статус или нажмите «Завершить задачу»."
        if error:
            return self._task_form(task, q=q, state=state, submitted=data, error=error)
        status_changed = status != old_status
        label_changed = status_changed or [label for label in task.labels if label in STATUS_LABELS] != [status]
        due_changed = str(data.get("due", "")) != self._local_due(task)
        if label_changed or due_changed or title != task.title:
            try:
                saved = await self._vikunja.update_task(
                    task.id, title=title if title != task.title else None, due_date=due,
                    set_due_date=due_changed, done=status == STATUS_DONE if status_changed else None,
                    label_group=STATUS_LABELS if label_changed else None,
                    label_value=status if label_changed else None, expected_task=task,
                )
            except VikunjaError as exc:
                current = await self._vikunja.get_project_task(task.id)
                if current is None:
                    return _missing("tasks", "Задача недоступна.")
                return self._task_form(current, q=q, state=state, status=409 if exc.status == 409 else 502,
                                       error="Не удалось подтвердить все изменения. Проверьте текущие значения карточки.")
            if saved.title != title or _status(saved) != status or (due_changed and parse_dt(saved.due_date) != parse_dt(due)):
                return self._task_form(saved, q=q, state=state, status=409,
                                       error="Vikunja вернула другие значения. Проверьте карточку перед повтором.")
            self._store.audit("web", "update", task.id, "Карточка обновлена")
        raise web.HTTPSeeOther(_query(f"/tasks/{task.id}", q=q, state=state, notice="saved"))

    def _local_due(self, task: Task) -> str:
        due = parse_dt(task.due_date)
        return due.astimezone(self._zone).strftime("%Y-%m-%dT%H:%M") if due is not None else ""

    def _due_caption(self, task: Task) -> str:
        due = parse_dt(task.due_date)
        if due is None:
            return "Без срока"
        local = due.astimezone(self._zone)
        caption = f"{local.day} {_MONTHS[local.month - 1]} {local.year}, {local:%H:%M}"
        return f'<span class="due-label">Срок </span><time datetime="{local.isoformat()}">{caption}</time>'

    def _task_input(self, data) -> tuple[str, str | None, str]:
        title = str(data.get("title", "")).strip()
        if not title or len(title) > 250:
            return title, None, "Введите название задачи длиной от 1 до 250 символов."
        due = str(data.get("due", ""))
        if not due:
            return title, None, ""
        try:
            local = datetime.strptime(due, "%Y-%m-%dT%H:%M").replace(tzinfo=self._zone)
            return title, to_utc_iso(local), ""
        except (ValueError, OverflowError):
            return title, None, "Выберите дату и время срока в полях карточки."

    def _task_form(self, task: Task | None, *, key: str = "", q: str = "", state: str = "", notice: str = "",
                   submitted=None, error: str = "", status: int = 200) -> web.Response:
        heading = "Новая задача" if task is None else f"Задача #{task.id}"
        title = task.title if task else ""
        due = self._local_due(task) if task else ""
        selected = _status(task) if task else STATUS_TODO
        if submitted is not None:
            title = str(submitted.get("title", ""))
            due = str(submitted.get("due", ""))
            selected = str(submitted.get("status", selected))
        hidden = {"csrf": self._csrf, "q": q, "state": state}
        if task is None:
            hidden["key"] = key
            field = ""
            primary = "Создать задачу"
        else:
            hidden["revision"] = _revision(task)
            available = STATUS_LABELS if task.done else STATUS_LABELS[:-1]
            options = "".join(_option(item, item, selected) for item in available)
            field = f'<label>Статус<select name="status">{options}</select></label>'
            primary = "Сохранить изменения"
        complete = '' if task is None or task.done else '<button class="button secondary" name="intent" value="complete">Завершить задачу</button>'
        inputs = "".join(f'<input type="hidden" name="{name}" value="{escape(value)}">' for name, value in hidden.items())
        feedback = {"created": "Задача создана.", "saved": "Изменения сохранены.",
                    "partial": "Задача создана. Не удалось подтвердить установку метки статуса."}.get(notice, "")
        message = _message(error or feedback, error=bool(error or notice == "partial")) if error or feedback else ""
        description = strip_tags(task.description) if task else ""
        description = re.sub(r"(?:^|\n)flowci-event:web-[0-9a-f]{32}\s*$", "", description).strip()
        body = f'<section class="task-description"><h2>Описание</h2><p class="document-text">{escape(description)}</p></section>' if description else ""
        form = f'''{message}<form class="edit-form" method="post">
          {inputs}<label>Название<input name="title" value="{escape(title)}" required maxlength="250"></label>
          <div class="edit-grid"><label>Срок <small>{escape(self._timezone_name)}</small>
          <input type="datetime-local" name="due" value="{escape(due)}"></label>{field}</div>
          <div class="actions"><button class="button" name="intent" value="save">{primary}</button>{complete}</div>
        </form>{body}'''
        return _layout("tasks", heading, form, back=(_query("/tasks", q=q, state=state), "К задачам"),
                       status=status if status != 200 or not error else 422)

    async def _knowledge(self, request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()[:250]
        if self._bookstack is None:
            return _layout("knowledge", "База знаний", '<p class="empty">BookStack не подключён. Обратитесь к оператору FlowCI.</p>')
        form = f'''<form class="search" method="get" action="/knowledge">
          <label>Поиск по книге<input type="search" name="q" value="{escape(query)}" placeholder="Инструкция по установке" maxlength="250" required></label>
          <button class="button">Найти</button>
        </form>'''
        if not query:
            content = '<p class="empty">Введите название страницы или ключевое слово.</p>'
        else:
            try:
                pages = await self._bookstack.search(query)
            except BookStackError as exc:
                return _layout("knowledge", "База знаний", form + _message(str(exc), error=True), status=502)
            rows = "".join(f'<li><a href="{escape(_query(f"/knowledge/{page.id}", q=query))}">{escape(page.title)}</a></li>' for page in pages)
            content = f'<ul class="knowledge-list" aria-label="Результаты поиска">{rows}</ul>' if rows else '<p class="empty">Страниц по этому запросу нет. Попробуйте другое слово.</p>'
        return _layout("knowledge", "База знаний", form + content)

    async def _knowledge_page(self, request: web.Request) -> web.Response:
        page_id = request.match_info["page_id"]
        page = await self._bookstack.read_page(int(page_id)) if self._bookstack is not None and len(page_id) <= 10 else None
        if page is None:
            return _missing("knowledge", "Страница недоступна в настроенной книге.")
        back = (_query("/knowledge", q=request.query.get("q", "")[:250]), "К поиску")
        source = f'<a class="button secondary" href="{escape(page.url)}">Открыть в BookStack</a>'
        text = f'<article class="document-text">{escape(page.text)}</article>' if page.text else '<p class="empty">Откройте страницу в BookStack, чтобы посмотреть её содержимое.</p>'
        return _layout("knowledge", page.title, text, action=source, back=back)


def _status(task: Task) -> str:
    if task.done:
        return STATUS_DONE
    return next((item for item in STATUS_LABELS[:-1] if item in task.labels), STATUS_TODO)


def _revision(task: Task) -> str:
    return sha256(json.dumps((task.title, task.due_date, _status(task)), ensure_ascii=False).encode()).hexdigest()


def _query(path: str, **values: str) -> str:
    query = urlencode({key: value for key, value in values.items() if value})
    return f"{path}?{query}" if query else path


def _option(value: str, label: str, selected: str) -> str:
    active = " selected" if value == selected else ""
    return f'<option value="{escape(value)}"{active}>{escape(label)}</option>'


def _message(text: str, *, error: bool) -> str:
    style, role = ("error", "alert") if error else ("success", "status")
    return f'<p class="notice {style}" role="{role}">{escape(text)}</p>'


def _missing(section: str, message: str) -> web.Response:
    name = "Задачи" if section == "tasks" else "База знаний"
    return _layout(section, name, _message(message, error=True), status=404, back=(f"/{section}", f"В раздел «{name}»"))


def _layout(section: str, heading: str, content: str, *, action: str = "", back: tuple[str, str] | None = None,
            status: int = 200) -> web.Response:
    nav = []
    for key, name, origin in (("tasks", "Задачи", "Vikunja"), ("knowledge", "База знаний", "BookStack")):
        current = ' aria-current="page"' if key == section else ""
        nav.append(f'<a href="/{key}"{current}>{name}<small>{origin}</small></a>')
    breadcrumb = f'<a class="back" href="{escape(back[0])}">{escape(back[1])}</a>' if back else ""
    title = escape(heading)
    html = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · FlowCI</title><link rel="stylesheet" href="/assets/flowci.css"></head>
<body><a class="skip" href="#content">К содержимому</a><div class="workspace">
<aside class="rail"><a class="brand" href="/tasks">Flow<span>CI</span></a>
<nav aria-label="Разделы FlowCI">{"".join(nav)}</nav></aside>
<main id="content" class="work"><div class="sheet">{breadcrumb}
<header class="page-heading"><h1>{title}</h1>{action}</header>{content}</div></main>
</div></body></html>'''
    return web.Response(text=html, status=status, content_type="text/html", headers=_HEADERS)
