"""Веб-интерфейс для задач и базы знаний FlowCI."""

from __future__ import annotations

import asyncio
import hmac
import re
import secrets
import socket
from datetime import datetime
from hashlib import sha256
from html import escape
from pathlib import Path
from uuid import uuid4

from aiohttp import BasicAuth, web

from flowci import webauth
from flowci.bookstack import BookStack, BookStackError
from flowci.delivery import Delivery
from flowci.config import Settings, resolve_timezone
from flowci.formatting import STATUS_DONE, STATUS_LABELS, STATUS_TODO, parse_dt, strip_tags, to_utc_iso
from flowci.store import Store
from flowci.tasks import Task, TaskError
from flowci.task_backend import SQLiteTasks, TaskBackend

from flowci.components import PAGE, Page, action, message as _message, option as _option, url as _query
from flowci.workspace import DEFAULT, Workspace
from flowci.tasklist import revision as _revision, filters, priority_options, status as _status, task_list
from flowci.teamweb import TeamRoutes

_TASK_ERROR = "Не удалось получить задачи. Повторите попытку."


class FlowCIWeb(TeamRoutes):
    def __init__(self, settings: Settings, tasks: TaskBackend, store: Store, bookstack: BookStack | None) -> None:
        self._team = Workspace(store.path, settings.flowci_web_password)
        self._hosts = {"127.0.0.1", "localhost"}
        self._hosts.update(h.strip().lower() for h in settings.flowci_web_host.split(",") if h.strip())
        if settings.flowci_lan:
            self._hosts.add(socket.gethostname().lower())
        self._edit_lock = asyncio.Lock()
        self._auth_limit = asyncio.Semaphore(3)
        self._csrf_key = secrets.token_bytes(32)
        self._zone = resolve_timezone(settings.flowci_timezone)
        self._timezone_name = settings.flowci_timezone
        self._tasks_store = tasks
        self._local = isinstance(tasks, SQLiteTasks)
        self._store = store
        self._bookstack = bookstack
        self._delivery = Delivery(self._team, store, settings, tasks, self._local, bookstack)
        self._suite = settings.flowci_suite_host if re.fullmatch(r"[a-zA-Z0-9.-]+", settings.flowci_suite_host) else ""

    def register(self, app: web.Application) -> None:
        app.middlewares.append(self._access)
        self.register_team(app)
        if self._delivery.targets:
            app.cleanup_ctx.append(self._delivery.lifetime)
        app.router.add_get("/", self._home)
        app.router.add_get("/login", self._login)
        app.router.add_post("/login", self._login)
        app.router.add_post("/logout", self._logout)
        app.router.add_get("/assets/flowci.svg", self._icon)
        app.router.add_get("/favicon.ico", self._icon)
        app.router.add_get("/assets/flowci.js", self._js)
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
        if path in {"/health", "/v1/events", "/v1/worklogs", "/v1/projects", "/favicon.ico"} or path.startswith("/assets/"):
            return await handler(request)
        host = request.host.partition(":")[0].lower()
        local_ip = request.transport.get_extra_info("sockname")[0] if request.transport else None
        if host not in self._hosts and host != local_ip:
            raise web.HTTPForbidden()
        if path == "/login":
            return await handler(request)
        browser = "text/html" in request.headers.get("Accept", "")
        credential = request.cookies.get(webauth.COOKIE, "")
        login = webauth.session_login(self._team, credential)
        if not browser and request.headers.get("Authorization"):
            login = None
            try:
                identity = BasicAuth.decode(request.headers["Authorization"], encoding="utf-8")
            except ValueError:
                identity = None
            if identity:
                async with self._auth_limit:
                    if await asyncio.to_thread(self._team.authenticate, identity.login, identity.password):
                        login, credential = identity.login, identity.password
        if not login:
            if browser:
                target = str(request.rel_url) if request.method == "GET" else "/tasks"
                raise web.HTTPSeeOther(_query("/login", next=target))
            raise web.HTTPUnauthorized(headers={
                "WWW-Authenticate": 'Basic realm="FlowCI", charset="UTF-8"',
                "Cache-Control": "no-store",
            })
        csrf = hmac.new(self._csrf_key, f"flowci-web-form:{login}:{credential}".encode(), sha256).hexdigest()
        page = request[PAGE] = Page(self._team, login, csrf)
        if request.method == "POST":
            try:
                data = await request.post()
            except web.HTTPRequestEntityTooLarge:
                return page.render("import", "Размер файла превышен", _message(
                    "Выберите файл FlowCI до 512 КиБ.", error=True), back=("/import", "К импорту"), status=413)
            if any(not isinstance(value, str) and not (key == "file" and path == "/import") for key, value in data.items()):
                raise web.HTTPBadRequest()
            if not hmac.compare_digest(csrf.encode(), str(data.get("csrf", "")).encode()):
                raise web.HTTPForbidden()
        try:
            if request.method == "POST" and path.startswith("/tasks/"):
                async with self._edit_lock:
                    return await handler(request)
            return await handler(request)
        except TaskError:
            return page.render("tasks", "Задачи", _message(_TASK_ERROR, error=True), status=502)
        except ValueError as exc:
            return page.render("tasks", "Проверьте данные", _message(str(exc), error=True),
                               back=("/tasks", "К задачам"), status=422)
        except BookStackError as exc:
            return page.render("knowledge", "База знаний", _message(str(exc), error=True), status=502)

    async def _login(self, request):
        return await webauth.login(request, self._team, self._auth_limit)

    async def _logout(self, request):
        return webauth.logout(request, self._team)

    async def _icon(self, request):
        return web.FileResponse(Path(__file__).with_name("flowci.svg"))

    async def _home(self, request: web.Request) -> web.Response:
        raise web.HTTPSeeOther("/tasks")

    async def _css(self, request: web.Request) -> web.Response:
        return web.FileResponse(Path(__file__).with_name("webui.css"))

    async def _font(self, request: web.Request) -> web.Response:
        return web.FileResponse(Path(__file__).with_name("fonts") / request.match_info["font"])

    async def _js(self, request):
        return web.FileResponse(Path(__file__).with_name("webui.js"))

    async def _tasks(self, request):
        return task_list(request[PAGE], await self._tasks_store.list_tasks(), self._team, request.query, self._zone)

    async def _new_task(self, request):
        return await self._task_form(request, None, key=uuid4().hex)

    async def _task(self, request):
        task = await self._find_task(request)
        if task is None:
            return request[PAGE].missing("tasks", "Задача недоступна.")
        return await self._task_form(request, task, notice=request.query.get("notice", ""))

    async def _fields(self, data, task_id):
        project = str(data.get("system", DEFAULT))
        owner = str(data.get("assignee", ""))
        parent = str(data.get("parent", ""))
        if parent and (not re.fullmatch(r"[1-9][0-9]{0,9}", parent)
                       or await self._tasks_store.get_project_task(int(parent)) is None):
            raise ValueError("Родительская задача недоступна.")
        binding = (project, owner, int(parent) if parent else None)
        self._team.assign(task_id, *binding, check=True)
        return binding

    def _binding(self, task):
        return self._team.assignments().get(task.id, (DEFAULT, "", None))

    async def _find_task(self, request: web.Request) -> Task | None:
        task_id = request.match_info["task_id"]
        return await self._tasks_store.get_project_task(int(task_id)) if len(task_id) <= 10 else None

    async def _create_task(self, request: web.Request) -> web.Response:
        page = request[PAGE]
        data = await request.post()
        title, due, error = self._task_input(data)
        key = str(data.get("key", ""))
        if re.fullmatch(r"[0-9a-f]{32}", key) is None:
            raise web.HTTPBadRequest()
        try:
            binding = await self._fields(data, 0)
        except ValueError as exc:
            error = str(exc)
        if error:
            return await self._task_form(request, None, key=key, submitted=data, error=error)
        meta_key = f"web-create:{key}"
        marker = f"flowci-event:web-{key}"

        def remember(task: Task) -> None:
            if not self._local:
                self._team.assign(task.id, *binding)
            self._store.set_meta(meta_key, str(task.id))
            self._store.audit(page.login, "create", task.id, "Задача создана")

        if not self._store.claim_meta(meta_key):
            task_id = self._store.get_meta(meta_key)
            if task_id:
                raise web.HTTPSeeOther(f"/tasks/{task_id}")
            saved = await self._tasks_store.find_task_by_marker(marker)
            if saved is not None:
                remember(saved)
                raise web.HTTPSeeOther(f"/tasks/{saved.id}")
            return page.render("tasks", "Создание задачи", _message(
                "Эта форма уже отправлена. Проверьте список задач перед созданием новой.", error=True,
            ), status=409, back=("/tasks", "К задачам"))

        try:
            task = await self._tasks_store.create_task(title=title, description="", due_date=due, labels=[STATUS_TODO],
                                                   priority=int(data.get("priority", 0)),
                                                   on_created=remember, event_marker=marker,
                                                   **({"binding": binding} if self._local else {}))
        except TaskError:
            saved_id = self._store.get_meta(meta_key)
            if saved_id:
                raise web.HTTPSeeOther(f"/tasks/{saved_id}?notice=partial") from None
            return page.render("tasks", "Создание задачи", _message(
                "Не удалось подтвердить создание задачи. Проверьте список задач перед повторной попыткой.", error=True,
            ), status=502, back=("/tasks", "К задачам"))
        raise web.HTTPSeeOther(_query(f"/tasks/{task.id}", **filters(request.query), notice="created"))

    async def _update_task(self, request: web.Request) -> web.Response:
        page = request[PAGE]
        task = await self._find_task(request)
        if task is None:
            return page.missing("tasks", "Задача недоступна.")
        data = await request.post()
        previous = self._binding(task)
        if data.get("revision") != _revision(task, previous):
            return await self._task_form(request, task, status=409,
                                   error="Карточка изменилась. Проверьте последние значения перед сохранением.")
        if "move" in data:
            target = data.get("move")
            if task.done or target not in STATUS_LABELS[:-1]:
                return await self._task_form(request, task, status=422,
                    error="Завершить или возобновить задачу можно в карточке.")
            if target != _status(task):
                try:
                    moved = await self._tasks_store.update_task(task.id, label_group=STATUS_LABELS,
                                                            label_value=target, expected_task=task)
                except TaskError:
                    moved = await self._find_task(request)
                if moved is None or _status(moved) != target:
                    return page.render("tasks", "Проверьте статус", _message(
                        "Не удалось подтвердить перемещение. Обновите доску.", error=True),
                        back=(_query("/tasks", **filters(request.query)), "К доске"), status=409)
                self._store.audit(page.login, "move", task.id, target)
            raise web.HTTPSeeOther(_query("/tasks", **filters(request.query)))
        title, due, error = self._task_input(data)
        try:
            binding = await self._fields(data, task.id) if "system" in data else previous
        except ValueError as exc:
            error = str(exc)
        old_status = _status(task)
        status = STATUS_DONE if data.get("intent") == "complete" else str(data.get("status", ""))
        if status not in STATUS_LABELS or (status == STATUS_DONE and old_status != STATUS_DONE and data.get("intent") != "complete"):
            error = "Выберите доступный статус или нажмите «Завершить задачу»."
        if error:
            return await self._task_form(request, task, submitted=data, error=error)
        status_changed = status != old_status
        label_changed = status_changed or [label for label in task.labels if label in STATUS_LABELS] != [status]
        due_changed = str(data.get("due", "")) != self._local_due(task)
        priority = int(data.get("priority", task.priority))
        local_assignment = self._local and binding != previous
        if label_changed or due_changed or title != task.title or priority != task.priority or local_assignment:
            try:
                saved = await self._tasks_store.update_task(
                    task.id, title=title if title != task.title else None, due_date=due,
                    priority=priority if priority != task.priority else None, set_due_date=due_changed, done=status == STATUS_DONE if status_changed else None,
                    label_group=STATUS_LABELS if label_changed else None,
                    label_value=status if label_changed else None, expected_task=task,
                    **({"binding": binding} if local_assignment else {}),
                )
            except TaskError as exc:
                current = await self._tasks_store.get_project_task(task.id)
                if current is None:
                    return page.missing("tasks", "Задача недоступна.")
                return await self._task_form(request, current, status=409 if exc.status == 409 else 502,
                                       error="Не удалось подтвердить все изменения. Проверьте текущие значения карточки.")
            if saved.title != title or saved.priority != priority or _status(saved) != status or (due_changed and parse_dt(saved.due_date) != parse_dt(due)):
                return await self._task_form(request, saved, status=409,
                                       error="Значения задачи изменились. Проверьте карточку перед повтором.")
            self._store.audit(page.login, "update", task.id, "Карточка обновлена")
        if binding != previous:
            if not self._local:
                self._team.assign(task.id, *binding)
            self._store.audit(page.login, "assign", task.id, "Обновлены проект и назначение")
        raise web.HTTPSeeOther(_query(f"/tasks/{task.id}", **filters(request.query), notice="saved"))

    def _local_due(self, task: Task) -> str:
        due = parse_dt(task.due_date)
        return due.astimezone(self._zone).strftime("%Y-%m-%dT%H:%M") if due is not None else ""

    def _task_input(self, data) -> tuple[str, str | None, str]:
        title = str(data.get("title", "")).strip()
        if str(data.get("priority", "0")) not in ("0", "1", "2", "3", "4", "5"):
            return title, None, "Выберите приоритет."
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

    async def _task_form(self, request, task: Task | None, *, key: str = "", notice: str = "",
                   submitted=None, error: str = "", status: int = 200) -> web.Response:
        heading = "Новая задача" if task is None else f"Задача #{task.id}"
        title = task.title if task else ""
        due = self._local_due(task) if task else ""
        selected = _status(task) if task else STATUS_TODO
        if submitted is not None:
            title = str(submitted.get("title", ""))
            due = str(submitted.get("due", ""))
            selected = str(submitted.get("status", selected))
        page = request[PAGE]
        context = filters(request.query)
        values = submitted if submitted is not None else ({} if task else request.query)
        project, owner, parent = self._binding(task) if task else (context.get("project", DEFAULT), "", None)
        project = values.get("system", project)
        owner = values.get("assignee", owner)
        parent = str(values.get("parent", parent or ""))
        priority = str(task.priority if task else 0)
        if submitted is not None:
            priority = str(submitted.get("priority", priority))
        hidden = {"csrf": page.csrf}
        choices = await self._tasks_store.list_tasks()
        parents = "".join(_option(str(t.id), f"#{t.id} {t.title}", parent) for t in choices if not task or t.id != task.id)

        if task is None:
            hidden["key"] = key
            field = ""
            primary = "Создать задачу"
        else:
            hidden["revision"] = _revision(task, self._binding(task))
            available = STATUS_LABELS if task.done else STATUS_LABELS[:-1]
            options = "".join(_option(item, item, selected) for item in available)
            field = f'<label>Статус<select name="status">{options}</select></label>'
            primary = "Сохранить изменения"
        complete = '' if task is None or task.done else '<button class="button secondary" name="intent" value="complete">Завершить задачу</button>'
        inputs = "".join(f'<input type="hidden" name="{name}" value="{escape(value)}">' for name, value in hidden.items())
        feedback = {"created": "Задача создана.", "saved": "Изменения сохранены.", "logged": "Результат записан.",
                    "partial": "Задача создана. Не удалось подтвердить установку метки статуса."}.get(notice, "")
        message = _message(error or feedback, error=bool(error or notice == "partial")) if error or feedback else ""
        description = strip_tags(task.description) if task else ""
        description = re.sub(r"(?:^|\n)flowci-event:web-[0-9a-f]{32}\s*$", "", description).strip()
        body = f'<section class="task-description"><h2>Описание</h2><p class="document-text">{escape(description)}</p></section>' if description else ""
        form = f'''{message}<form class="edit-form" method="post">
          {inputs}<label>Название<textarea rows="1" name="title" required maxlength="250">{escape(title)}</textarea></label>
          <div class="edit-grid">
          <label>Проект<select name="system">{page.project_options(project)}</select></label>
          <label>Ответственный<select name="assignee"><option value="">Не назначен</option>{page.member_options(owner, True)}</select></label>
          <label>Родительская задача<select name="parent"><option value="">Нет</option>{parents}</select></label>
          <label>Приоритет<select name="priority">{priority_options(priority)}</select></label>
          <label>Срок <small>{escape(self._timezone_name)}</small>
          <input type="datetime-local" name="due" value="{escape(due)}"></label>{field}</div>
          <div class="actions"><button class="button" name="intent" value="save">{primary}</button>{complete}</div>
        </form>{body}'''
        actions = ""
        if task:
            actions = action(_query("/tasks/new", project=project, parent=str(task.id)), "Подзадача", secondary=True)
            assignments = self._team.assignments()
            children = [t for t in choices if assignments.get(t.id, (None, None, None))[2] == task.id]
            if children:
                form += '<h2>Подзадачи</h2><ul class="plain">' + "".join(
                    f'<li><a href="/tasks/{t.id}">#{t.id} {escape(t.title)}</a> · {_status(t)}</li>' for t in children) + '</ul>'
            form += self.result_form(page, task)
        return page.render("tasks", heading, form, back=(_query("/tasks", **context), "К задачам"),
                           action=actions, status=status if status != 200 or not error else 422)

    async def _knowledge_page(self, request: web.Request) -> web.Response:
        page = request[PAGE]
        page_id = request.match_info["page_id"]
        article = await self._bookstack.read_page(int(page_id)) if self._bookstack is not None and len(page_id) <= 10 else None
        if article is None:
            return page.missing("knowledge", "Страница недоступна в настроенной книге.")
        back = (_query("/knowledge", q=request.query.get("q", "")[:250]), "К поиску")
        link = f"http://{self._suite}:8086/link/{article.id}" if self._suite else article.url
        source = f'<a class="button secondary" href="{escape(link)}">Открыть в BookStack</a>'
        text = f'<article class="document-text">{escape(article.text)}</article>' if article.text else '<p class="empty">Откройте страницу в BookStack, чтобы посмотреть её содержимое.</p>'
        return page.render("knowledge", article.title, text, action=source, back=back)
