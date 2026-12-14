"""Список и доска используют один срез задач и одинаковые ссылки на карточки."""

import json
from hashlib import sha256
from collections import defaultdict
from datetime import datetime
from html import escape

from flowci.components import action, duration, icon, marker, option, person, url
from flowci.formatting import STATUS_DONE, STATUS_LABELS, STATUS_TODO, parse_dt
from flowci.workspace import DEFAULT

STATUS_KEYS = dict(zip(STATUS_LABELS, ("todo", "doing", "blocked", "done"), strict=True))
PRIORITIES = ("Не задан", "Низкий", "Обычный", "Средний", "Высокий", "Срочный")
FILTERS = ("q", "state", "project", "owner", "scope", "view", "priority", "sort")


def filters(data):
    return {k: str(data.get(k, ""))[:250] for k in FILTERS if data.get(k)}


def status(task):
    if task.done:
        return STATUS_DONE
    return next((item for item in STATUS_LABELS[:-1] if item in task.labels), STATUS_TODO)



def revision(task, binding) -> str:
    fields = (task.title, task.due_date, status(task), task.priority, binding)
    return sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def priority_options(selected):
    return "".join(option(str(i), name, selected) for i, name in enumerate(PRIORITIES))


def task_list(page, tasks, team, params, zone):
    assignments = team.assignments()
    totals = {r["task"]: r["total"] for r in team.rows("SELECT task,sum(minutes) total FROM worklogs GROUP BY task")}
    now = datetime.now(zone)
    selected = filters(params)
    board = selected.get("view") == "board"
    scope = selected.get("scope", "")
    project = selected.get("project", "")
    query = selected.get("q", "").strip()
    state = selected.get("state", "")
    owner = selected.get("owner", "")
    priority = selected.get("priority", "")
    sort = selected.get("sort", "")

    def link(**updates):
        return escape(url("/tasks", **(selected | updates)))

    def info(task):
        return assignments.get(task.id, (DEFAULT, "", None))

    def overdue(task):
        due = parse_dt(task.due_date)
        return bool(due and due < now and not task.done)

    tasks = [t for t in tasks if (not project or info(t)[0] == project) and
             (not owner or (info(t)[1] or "-") == owner) and
             (not state or STATUS_KEYS[status(t)] == state) and
             (not priority or str(t.priority) == priority) and
             (not query or query.casefold() in t.title.casefold() or query == f"#{t.id}")]
    scopes = {"": ("Все", tasks), "mine": ("Мои", [t for t in tasks if info(t)[1] == page.login]),
              "late": ("Просрочены", [t for t in tasks if overdue(t)]),
              "done": ("Завершены", [t for t in tasks if t.done])}
    tabs = ""
    for key, (title, items) in scopes.items():
        current = ' aria-current="true"' if key == scope else ""
        tabs += f'<a href="{link(scope=key)}"{current}>{title} <span>{len(items)}</span></a>'
    tasks = scopes.get(scope, scopes[""])[1]
    if sort == "priority":
        tasks = sorted(tasks, key=lambda t: -t.priority)
    elif sort == "due":
        tasks = sorted(tasks, key=lambda t: parse_dt(t.due_date) or datetime.max.replace(tzinfo=zone))
    elif sort == "time":
        tasks = sorted(tasks, key=lambda t: -totals.get(t.id, 0))

    views = "".join(f'<a href="{link(view=k)}" aria-current="{str(board == bool(k)).lower()}">{icon(k or "list")}{label}</a>'
                    for k, label in (("", "Список"), ("board", "Доска")))
    states = "".join(option(key, title, state) for title, key in STATUS_KEYS.items())
    sorting = "".join(option(k, v, sort) for k, v in (("", "По умолчанию"), ("priority", "По приоритету"),
                                                     ("due", "По сроку"), ("time", "По трудозатратам")))
    extra = bool(owner or state or priority or sort)
    reset = f'<a href="{link(q="", project="", owner="", state="", priority="", sort="")}">Сбросить</a>' if any(
        (query, project, owner, extra)) else ""
    controls = f'''<div class="toolbar"><nav class="tabs" aria-label="Выборка">{tabs}</nav>
        <div class="switch">{views}</div></div>
        <form class="filters" action="/tasks">
        <input type="hidden" name="scope" value="{escape(scope)}"><input type="hidden" name="view" value="{"board" if board else ""}">
        <div class="find"><button aria-label="Найти задачи">{icon("search")}</button><input type="search" aria-label="Поиск по названию или номеру" name="q"
        placeholder="Поиск задач" maxlength="250" value="{escape(query)}"></div>
        <label class="check density"><input type="checkbox" id="density">Приоритет и время</label>
        <button class="button secondary more" type="button" aria-controls="extra" aria-expanded="{str(extra).lower()}">{icon("filter")}Фильтры</button>
        <div id="extra">
        <label>Проект<select name="project"><option value="">Все проекты</option>{page.project_options(project)}</select></label>
        <label>Ответственный<select name="owner"><option value="">Все участники</option>
        {option("-", "Без ответственного", owner)}{page.member_options(owner)}</select></label>
        <label>Статус<select name="state"><option value="">Все статусы</option>{states}</select></label>
        <label>Приоритет<select name="priority"><option value="">Любой</option>{priority_options(priority)}</select></label>
        <label>Порядок<select name="sort">{sorting}</select></label>
        <button class="button">Применить</button></div>{reset}</form>'''
    index = {t.id: t for t in tasks}
    children = defaultdict(list)
    for task in tasks:
        parent = info(task)[2]
        children[parent if parent in index else None].append(task)

    def row(task, depth=0):
        name, login, parent = info(task)
        owner = person(page.members[login]["name"], True) if login else '<span class="meta">Не назначен</span>'
        due = parse_dt(task.due_date)
        date_text = "Без срока"
        if due:
            local = due.astimezone(zone)
            days = (local.date() - now.date()).days
            month = "янв фев мар апр мая июн июл авг сен окт ноя дек".split()[local.month-1]
            caption = {0: "Сегодня", 1: "Завтра", -1: "Вчера"}.get(days, f"{local.day} {month}")
            if local.year != now.year and abs(days) > 1:
                caption += f" {local.year}"
            date_text = f'<time datetime="{local.isoformat()}" title="{local:%d.%m.%Y %H:%M}">{caption}</time>'
        late = overdue(task)
        if late:
            date_text += "<small>Просрочено</small>"
        toggle = ""
        if children[task.id] and not board:
            toggle = f'<button class="toggle" aria-expanded="true" aria-label="Подзадачи #{task.id}">{icon("arrow")}</button>'
        elif parent:
            toggle = icon("branch")
        p = min(5, max(0, task.priority))
        time = duration(totals[task.id]) if task.id in totals else "—"
        state = status(task)
        href = escape(url(f"/tasks/{task.id}", **selected))
        move = ""
        if board and not task.done:
            buttons = "".join(f'<button name="move" value="{label}">{label}</button>'
                              for label in STATUS_LABELS[:-1] if label != state)
            move = f'''<details class="move"><summary>Переместить</summary>
            <form method="post" action="{href}">{page.hidden}
            <input type="hidden" name="revision" value="{revision(task, info(task))}">{buttons}</form></details>'''
        return f'''<li class="task-row level{min(depth,3)}" data-id="{task.id}" data-parent="{parent or ""}">
        <div class="identity">{toggle}<a class="row-title" href="{href}"><span>{escape(task.title)}{'<small class="urgent">Срочно</small>' if p == 5 else ""}</span>
        <span class="meta">#{task.id} {marker(page.projects[name])}{escape(name)}{f" · Подзадача #{parent}" if parent and (board or not depth) else ""}</span></a></div>
        <span class="status {STATUS_KEYS[state]}">{state}</span>{owner}
        <span class="priority p{p}"><i aria-hidden="true"></i>{PRIORITIES[p]}</span>
        <span class="due{" late" if late else ""}">{icon("calendar")}{date_text}</span>
        <span class="hours" aria-label="Трудозатраты {time}">{time}</span>{move}</li>'''

    if not tasks:
        content = ('<p class="empty">Нет подходящих задач. <a href="/tasks">Показать все задачи</a></p>' if selected
                   else '<p class="empty">Создайте первую задачу или <a href="/projects">добавьте проект</a>.</p>')
    elif board:
        content = '<div class="board">'
        for label, key in STATUS_KEYS.items():
            items = [t for t in tasks if status(t) == label]
            content += f'<section data-state="{label}"><h2 class="status {key}">{label} · {len(items)}</h2><ul class="plain">'
            content += "".join(row(t) for t in items) or '<li class="meta">Нет задач</li>'
            content += '</ul></section>'
        content += '</div>'
    else:
        content = '''<div class="list-heading" aria-hidden="true"><span>Задача</span><span>Статус</span>
        <span>Ответственный</span><span class="rank">Приоритет</span><span>Срок</span><span class="spent">Время</span></div>
        <ul class="task-list" aria-label="Список задач">'''
        stack = [(t, 0) for t in reversed(children[None])]
        while stack:
            task, depth = stack.pop()
            content += row(task, depth)
            stack.extend((t, depth+1) for t in reversed(children[task.id]))
        content += '</ul>'
    actions = '<div class="actions">' + action(
        url("/tasks/new", **selected), "Новая задача") + '</div>'
    return page.render("tasks", project if project in page.projects else "Задачи", controls + content, action=actions, project=project)
