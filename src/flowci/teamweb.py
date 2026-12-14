"""Команда, импорт, отчёты и встроенная база знаний."""

import asyncio
import base64
import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from uuid import uuid4

from aiohttp import web

from flowci.bookstack import BookStackError
from flowci.components import PAGE, SOURCES, action, duration, icon, marker, message, person, url
from flowci.tasks import TaskError
from flowci.vikunja import VikunjaError
from flowci.worklog import LIMIT, unpack, validate
from flowci.workspace import digest


def period(params, today):
    preset = params.get("period", "week")
    if preset == "today":
        return today, today
    if preset == "week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)
    if preset == "month":
        return today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if preset == "custom":
        start, end = (date.fromisoformat(params.get(key, "")) for key in ("start", "end"))
        if start <= end:
            return start, end
    raise ValueError


class TeamRoutes:
    def register_team(self, app):
        for path, handler in (("/team", self._members), ("/projects", self._projects),
                              ("/account", self._account), ("/import", self._import),
                              (r"/knowledge/project/{id:[0-9]+}", self._document)):
            app.router.add_get(path, handler)
            app.router.add_post(path, handler)
        app.router.add_get("/reports", self._reports)
        app.router.add_get("/agents", self._agents)
        app.router.add_get("/worklog.py", self._client)
        app.router.add_post("/v1/worklogs", self._receive)
        app.router.add_post(r"/tasks/{task_id:[0-9]+}/results", self._result)

    async def _client(self, request):
        return web.FileResponse(Path(__file__).with_name("worklog.py"), headers={
            "Content-Disposition": 'attachment; filename="worklog.py"', "Content-Type": "application/octet-stream"})

    async def _members(self, request):
        page = request[PAGE]
        notice = message("Изменения сохранены.") if "saved" in request.query else ""
        if request.method == "POST":
            if not page.admin:
                raise web.HTTPForbidden()
            data = await request.post()
            try:
                await asyncio.to_thread(self._team.save_member, data.get("login", "").strip(),
                                        data.get("name", "").strip(), data.get("password", ""),
                                        data.get("active") == "yes", create="create" in data)
            except ValueError as exc:
                return page.render("team", "Команда", message(str(exc), error=True),
                                   back=("/team", "К участникам"), status=422)
            raise web.HTTPSeeOther("/team?saved=1")
        rows = ""
        for login, member in page.members.items():
            active = member["active"]
            role = "Администратор" if login == "flowci" else "Участник" if active else "Отключён"
            form = ""
            if page.admin and login != "flowci":
                form = f'''<details><summary>Изменить</summary><form method="post" class="edit-form">
                {page.hidden}<input type="hidden" name="login" value="{login}">
                <label>Имя<input name="name" required maxlength="80" value="{escape(member["name"])}"></label>
                <label>Новый пароль<input type="password" name="password" autocomplete="new-password" minlength="10" maxlength="256"></label>
                <small>При смене пароля или отключении доступа ключ агента перестанет действовать.</small>
                <label class="check"><input type="checkbox" name="active" value="yes" {"checked" if active else ""}>Доступ разрешён</label>
                <button class="button">Сохранить</button></form></details>'''
            rows += f'''<li><div class="line">{person(member["name"])}<span class="meta">{login} · {role}</span>
            <a href="/reports?login={login}">Отчёт</a></div>{form}</li>'''
        if page.admin:
            notice += f'''<details class="create"><summary>{icon("plus")}Добавить участника</summary>
            <form method="post" class="edit-form">{page.hidden}<input type="hidden" name="create" value="1">
            <label>Имя и фамилия<input name="name" required maxlength="80"></label>
            <div class="edit-grid"><label>Логин<input name="login" required maxlength="48" placeholder="ivan.petrov" autocomplete="off"></label>
            <label>Пароль от 10 символов<input name="password" required type="password" minlength="10" maxlength="256" autocomplete="new-password"></label></div>
            <button class="button">Создать учётную запись</button></form></details>'''
        return page.render("team", "Команда", notice + f'<ul class="plain directory">{rows}</ul>')

    async def _agents(self, request):
        page = request[PAGE]
        return page.render("agents", "Агенты ИИ", f'''
        <section class="guide">
        <p>Хук ведёт локальный журнал работы. Когда понадобится отчёт, попросите агента в чате собрать результаты за день.</p>
        <h2>1. Скачайте клиент</h2>
        <p>Сохраните файл в корне рабочего проекта. Нужен Python 3.11 или новее.</p>
        <a class="button" download href="/worklog.py">{icon("file")}Скачать worklog.py</a>
        <h2>2. Подключите проект</h2>
        <div class="edit-grid" id="settings" data-login="{page.login}">
        <label>Агент<select id="client"><option value="codex">Codex</option><option value="cursor">Cursor</option>
        <option value="opencode">OpenCode</option><option value="all">Все три</option></select></label>
        <label>Проект<select id="system">{page.project_options("")}</select></label>
        <label>Описание результата<select id="style"><option value="full">Подробное</option><option value="brief">Краткое</option></select></label>
        <label>Система<select id="platform"><option value="python3">macOS или Linux</option><option value="py -3">Windows · PowerShell</option></select></label>
        </div>
        <p id="format-hint">В отчёте будут цель, изменения, результат для команды, проверки и оставшиеся вопросы.</p>
        <p>Выполните команду в терминале из корня проекта. Логин FlowCI <strong>{page.login}</strong>.</p>
        <div class="snippet"><code id="command"></code><button class="button secondary" data-copy="command">Скопировать</button></div>
        <noscript>Включите JavaScript для сборки команды или выполните <code>python3 worklog.py setup --help</code>.</noscript>
        <p>Команда обновит AGENTS.md и добавит хук в настройки проекта. Откройте новую сессию. Если редактор попросит проверить хук, просмотрите команду и подтвердите её.</p>
        <details><summary>Что запишет хук и как это проверить</summary>
        <p>В журнал попадают время события, тип действия и хеш идентификатора сессии. Код, команды и переписка в журнал не попадают. Агент по инструкции сохраняет факты и оценку активных минут. Для этого ему нужен доступ к запуску клиента.</p>
        <p>После первого ответа проверьте журнал командой <code id="journal">python3 worklog.py journal</code>. Пустой журнал означает, что пока нет событий или заметок за сегодня. Проверьте разрешения редактора и корневую папку проекта.</p></details>
        <h2>3. Запросите результат в чате</h2>
        <div class="snippet"><span id="prompt">Собери результаты за сегодня для FlowCI. Покажи отчёт по задачам и подготовь файл для импорта.</span>
        <button class="button secondary" data-copy="prompt">Скопировать</button></div>
        <p>В файл попадут все готовые записи за день по вашему логину. Перенесите JSON в сеть компании и <a href="/import">проверьте файл</a> перед импортом.
        Для отправки из рабочей сети можно подключить <a href="/account">личный ключ</a>.</p>
        </section>''')

    async def _account(self, request):
        page = request[PAGE]
        notice = ""
        if request.method == "POST":
            token = self._team.rotate_token(page.login, "revoke" in await request.post())
            notice = (message("Скопируйте ключ сейчас. Повторно он не отображается.") +
                      f'<input aria-label="Ключ агента" readonly value="{token}">') if token else message("Ключ отозван.")
        return page.render("", "Профиль", f'''<p>{person(page.members[page.login]["name"])} · {page.login}</p>
        {action("/agents", "Настроить агента", "agents", True)}
        <section class="guide"><h2>Отправка из рабочей сети</h2>
        <p>Для отправки готового отчёта задайте в окружении агента <code>FLOWCI_URL</code> и <code>FLOWCI_WORK_TOKEN</code>. Держите ключ вне проекта.</p>
        <p>Ключ позволяет добавлять ваши результаты и документацию. Новый ключ заменит предыдущий.</p>
        {notice}<form method="post" class="actions">{page.hidden}<button class="button">Выпустить новый ключ</button>
        <button class="button secondary" name="revoke">Отозвать ключ</button></form></section>''')

    async def _projects(self, request):
        page = request[PAGE]
        notice = ""
        if request.method == "POST":
            data = await request.post()
            try:
                self._team.save_project(data.get("name", "").strip(), data.get("overview", "").strip())
            except ValueError as exc:
                notice = message(str(exc), error=True)
            else:
                raise web.HTTPSeeOther("/projects?saved=1")
        elif "saved" in request.query:
            notice = message("Проект создан. Теперь можно добавить задачи и документацию.")
        rows = ""
        for name, info in page.projects.items():
            rows += f'''<li class="line"><strong>{marker(info)} {escape(name)}</strong>
            <a href="{escape(url("/tasks", project=name))}">Задачи</a>
            <a href="/knowledge/project/{info["id"]}">Документация</a>
            <a href="{escape(url("/reports", project=name))}">Отчёт</a></li>'''
        return page.render("projects", "Проекты", notice + f'''<details class="create"><summary>{icon("plus")}Новый проект</summary>
        <form method="post" class="edit-form">{page.hidden}<label>Название проекта или системы<input required name="name" maxlength="100"></label>
        <label>Описание для базы знаний<textarea name="overview" maxlength="12000"></textarea></label>
        <button class="button">Создать проект</button></form></details><ul class="plain directory">{rows}</ul>''',
                           status=422 if request.method == "POST" else 200)

    async def _batch(self, raw, login, preview=False):
        entries = unpack(raw, login)
        ids = set()
        if any(e["task_id"] for e in entries):
            ids = {t.id for t in await self._tasks_store.list_tasks()}
        return self._team.record(login, entries, ids, preview=preview)

    async def _receive(self, request):
        header = request.headers.get("Authorization", "")
        login = self._team.token_owner(header[7:]) if header.startswith("Bearer ") else None
        if not login:
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            added, duplicates = await self._batch(await request.read(), login)
        except web.HTTPRequestEntityTooLarge:
            return web.json_response({"error": "file_too_large"}, status=413)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=422)
        except VikunjaError:
            return web.json_response({"error": "vikunja_unavailable"}, status=503)
        except TaskError:
            return web.json_response({"error": "tasks_unavailable"}, status=503)
        return web.json_response({"ok": True, "added": len(added), "duplicates": duplicates})

    async def _import(self, request):
        page = request[PAGE]
        notice, status = "", 200
        if request.method == "POST":
            data = await request.post()
            preview = "payload" not in data
            try:
                if preview:
                    upload = data.get("file")
                    if not isinstance(upload, web.FileField):
                        raise ValueError("Выберите файл с результатами.")
                    raw = upload.file.read(LIMIT+1)
                else:
                    raw = base64.b64decode(data["payload"], validate=True)
                added, repeats = await self._batch(raw, page.login, preview)
            except ValueError as exc:
                status, notice = 422, message(str(exc), error=True)
            else:
                total = duration(sum(item["minutes"] for item in added))
                if added and preview:
                    rows = "".join(f'''<li><div class="meta">{item["date"]} · {escape(item["project"])} ·
                        {SOURCES[item["source"]]} · {duration(item["minutes"])} {("#"+str(item["task_id"])) if item["task_id"] else ""}</div>
                        <div class="document-text">{escape(item["result"])}</div><p class="document-text">{escape(item["topic"])} {escape(item["documentation"])}</p></li>'''
                        for item in added)
                    return page.render("import", "Проверка файла", f'''<p>Новых записей — {len(added)} · {total}. Повторов — {repeats}.</p>
                        <ul class="plain directory">{rows}</ul><form class="actions" method="post">
                        {page.hidden}<input type="hidden" name="payload" value="{base64.b64encode(raw).decode()}">
                        <button class="button">Импортировать</button><a class="button secondary" href="/import">Отмена</a></form>''')
                notice = message(f"Добавлено записей — {len(added)} ({total}). Пропущено повторов — {repeats}.")
                notice += f'<a href="/reports?login={page.login}">Открыть мой отчёт</a>'
        return page.render("import", "Импорт результатов", notice + f'''
            <form class="edit-form" method="post" enctype="multipart/form-data">{page.hidden}
            <label class="drop">{icon("import")}Выберите файл или перетащите его сюда
            <small>Экспорт FlowCI · JSON до 512 КиБ · {page.login}</small>
            <input type="file" name="file" accept=".json,application/json" required></label>
            <button class="button">Проверить файл</button></form>
            <section class="guide"><h2>Где взять файл</h2>
            <p>Один раз <a href="/agents">настройте хук</a> для Cursor, Codex или OpenCode.
            Попросите в чате «Подготовь файл для FlowCI за сегодня». Перенесите его в сеть компании. Повторы будут пропущены.</p>
            <a href="/worklog.py" download>Скачать worklog.py</a></section>''', status=status)

    def result_form(self, page, task):
        logs = self._team.logs(task=task.id)
        today = datetime.now(self._zone).date()
        project = page.projects[self._binding(task)[0]]
        return f'''<h2>Результаты · {duration(sum(r["minutes"] for r in logs))}</h2>
            <a href="/knowledge/project/{project["id"]}">Документация проекта</a>
            <details class="create"><summary>{icon("plus")}Записать результат</summary>
            <form method="post" action="/tasks/{task.id}/results" class="edit-form">{page.hidden}
            <input type="hidden" name="id" value="{uuid4().hex}">
            <div class="edit-grid"><label>Дата<input type="date" name="date" value="{today}" required></label>
            <label>Минуты<input type="number" name="minutes" min="1" max="1440" required></label></div>
            <label>Что изменилось<textarea required name="result" maxlength="3000" placeholder="Какую задачу решили и что теперь можно сделать?"></textarea></label>
            <label>Проверки и следующие шаги<textarea name="checks" maxlength="2000" placeholder="Что проверили, какой результат получили и что осталось?"></textarea></label>
            <button class="button">Добавить запись</button></form></details>''' + page.history(logs)

    async def _result(self, request):
        page = request[PAGE]
        task = await self._find_task(request)
        if not task:
            return page.missing("tasks", "Задача недоступна.")
        data = await request.post()
        try:
            result = data.get("result", "").strip()
            if checks := data.get("checks", "").strip():
                if not result:
                    raise ValueError("Опишите результат работы.")
                result += "\n\nПроверки и следующие шаги — " + checks
                if len(result) > 3000:
                    raise ValueError("Сократите текст результата и проверок до 2970 символов в сумме.")
            entry = validate(dict(id=data.get("id"), date=data.get("date"), task_id=task.id, source="manual",
                                  result=result, minutes=int(data.get("minutes", "0"))))
            self._team.record(page.login, [entry], {task.id})
        except ValueError as exc:
            return page.render("tasks", "Результат", message(str(exc), error=True),
                               back=(f"/tasks/{task.id}", "К задаче"), status=422)
        raise web.HTTPSeeOther(f"/tasks/{task.id}?notice=logged")

    async def _reports(self, request):
        page, params = request[PAGE], request.query
        login, project = params.get("login", ""), params.get("project", "")
        preset = params.get("period", "week")
        today = datetime.now(self._zone).date()
        try:
            start, end = period(params, today)
        except ValueError:
            return page.render("reports", "Отчёты", message("Проверьте начало и конец периода.", error=True),
                               back=("/reports", "Выбрать период"), status=422)
        logs = self._team.logs(start=str(start), end=str(end), login=login, project=project)
        totals = defaultdict(int)
        for log in logs:
            totals[log["login"]] += log["minutes"]
        tabs = ""
        for key, label in (("today", "Сегодня"), ("week", "Неделя"), ("month", "Месяц"), ("custom", "Свой период")):
            current = ' aria-current="true"' if key == preset else ""
            link = url("/reports", period=key, login=login, project=project, start=str(start), end=str(end))
            tabs += f'<a href="{escape(link)}"{current}>{label}</a>'
        custom = f'''<label>С<input type="date" name="start" value="{start}" required></label>
            <label>По<input type="date" name="end" value="{end}" required></label>''' if preset == "custom" else ""
        controls = f'''<nav class="tabs" aria-label="Период">{tabs}</nav>
            <form class="report-filter"><input type="hidden" name="period" value="{escape(preset)}">
            <label>Сотрудник<select name="login"><option value="">Весь отдел</option>{page.member_options(login)}</select></label>
            <label>Проект<select name="project"><option value="">Все проекты</option>{page.project_options(project)}</select></label>
            {custom}<button class="button secondary">Показать</button></form>
            <div class="summary"><strong>{duration(sum(totals.values()))}</strong>
            <span>{start:%d.%m.%Y} — {end:%d.%m.%Y} · Записей {len(logs)}</span></div>'''
        chart = ""
        if totals:
            bars = ""
            values = totals
            if login:
                values = defaultdict(int)
                for log in logs:
                    values[log["day"]] += log["minutes"]
            peak = max(values.values())
            for key, minutes in sorted(values.items(), key=lambda t: t[0] if login else -t[1]):
                label = date.fromisoformat(key).strftime("%d.%m.%Y") if login else person(page.members[key]["name"])
                target = dict(period="custom", login=login, start=key, end=key) if login else dict(
                    period=preset, login=key, start=str(start), end=str(end))
                href = url("/reports", project=project, **target)
                bars += f'''<a href="{escape(href)}">{label}<meter value="{minutes}" min="0" max="{peak}"></meter>
                    <b>{duration(minutes)}</b></a>'''
            chart = f'<div class="bars">{bars}</div><h2>Результаты работы</h2>{page.history(logs)}'
        else:
            chart = '<p class="empty">За этот период записей нет. Измените период или загрузите результаты.</p>'
        return page.render("reports", "Отчёты", controls + chart, action=action("/import", "Импорт", "import", True))

    async def _knowledge(self, request):
        page = request[PAGE]
        query = request.query.get("q", "").strip()[:250]
        content = f'''<form class="search" method="get" action="/knowledge">
            <label>Поиск по базе знаний<input type="search" name="q" value="{escape(query)}" placeholder="Проект, инструкция или решение" maxlength="250"></label>
            <button class="button">Найти</button></form>'''
        rows = ""
        matches = defaultdict(list)
        counts = defaultdict(int)
        for log in self._team.rows("SELECT project,topic,documentation,result FROM worklogs ORDER BY day DESC,rowid DESC"):
            name = log["project"]
            counts[name] += 1
            if query:
                for text in (log["topic"], log["documentation"], log["result"]):
                    if query.casefold() in text.casefold():
                        matches[name].append(text)
                        break
        for name, info in page.projects.items():
            if query and not matches[name] and query.casefold() not in (name+" "+info["overview"]).casefold():
                continue
            hint = (matches[name] or [info["overview"] or "Добавьте описание проекта"])[0]
            href = url(f'/knowledge/project/{info["id"]}', q=query)
            rows += f'''<li><a href="{escape(href)}">{marker(info)} {escape(name)}
                <span class="meta">{escape(hint[:130])} · Записей {counts[name]}</span></a></li>'''
        content += f'<ul class="knowledge-list">{rows}</ul>' if rows else '<p class="empty">Нет совпадений в FlowCI.</p>'
        if self._bookstack and query:
            content += '<h2>BookStack</h2>'
            try:
                pages = await self._bookstack.search(query)
            except BookStackError as exc:
                content += message(str(exc), error=True)
            else:
                rows = "".join(f'<li><a href="{escape(url(f"/knowledge/{p.id}", q=query))}">{escape(p.title)}</a></li>' for p in pages)
                content += f'<ul class="knowledge-list">{rows}</ul>' if rows else '<p class="empty">В книге нет совпадений.</p>'
        return page.render("knowledge", "База знаний", content, action=action("/projects", "Проекты", "projects", True))

    async def _document(self, request):
        page = request[PAGE]
        info = next((p for p in page.projects.values() if str(p["id"]) == request.match_info["id"]), None)
        if not info:
            return page.missing("knowledge", "Проект не найден.")
        name, overview = info["name"], info["overview"]
        notice = message("Описание обновлено.") if "saved" in request.query else ""
        if request.method == "POST":
            data = await request.post()
            try:
                self._team.save_project(name, data.get("overview", "").strip(), data.get("previous", ""))
            except ValueError as exc:
                return page.render("knowledge", name, message(str(exc), error=True),
                                   back=(request.path, "К проекту"), status=409)
            raise web.HTTPSeeOther(request.path + "?saved=1")
        logs = self._team.logs(project=name)
        topics = defaultdict(list)
        for log in logs:
            if log["topic"]:
                topics[log["topic"].casefold()].append(log)
        content = notice + f'''<article class="document-text">{escape(overview) or "Описание проекта пока не заполнено."}</article>
            <details class="create"><summary>Изменить описание</summary><form method="post" class="edit-form">
            {page.hidden}<input type="hidden" name="previous" value="{digest(overview)}">
            <label>Описание проекта<textarea name="overview" maxlength="12000">{escape(overview)}</textarea></label>
            <button class="button">Сохранить</button></form></details>'''
        for versions in topics.values():
            content += f'<section class="topic"><h2>{escape(versions[0]["topic"])}</h2>'
            for i, log in enumerate(versions):
                task = log["task"]
                link = f'<a href="/tasks/{task}">Задача #{task}</a>' if task else ""
                if i == 1:
                    content += f'<details><summary>Предыдущие версии ({len(versions)-1})</summary>'
                content += f'''<p class="meta">{log["day"]} · {SOURCES[log["source"]]} ·
                    {escape(page.members[log["login"]]["name"])} {link}</p>
                    <div class="document-text">{escape(log["documentation"])}</div>'''
            content += ('</details>' if len(versions) > 1 else '') + '</section>'
        if not topics:
            content += '<p class="empty">Инструкции появятся здесь, когда агент передаст тему и текст документации.</p>'
        content += '<h2>Журнал изменений</h2>' + page.history(logs)
        return page.render("knowledge", name, content, action=action(url("/tasks", project=name), "Задачи", "tasks", True),
                           back=(url("/knowledge", q=request.query.get("q")), "К базе знаний"))
