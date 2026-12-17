"""Общие компоненты серверного интерфейса FlowCI."""

from base64 import b64encode
from datetime import date
from hashlib import sha256
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from aiohttp import web


def _asset_url(extension: str) -> str:
    # Compute once at startup, including for offline upgrades with a warm browser cache.
    content = Path(__file__).with_name(f"webui.{extension}").read_bytes()
    return f"/assets/flowci.{extension}?v={sha256(content).hexdigest()[:16]}"


CSS_URL = _asset_url("css")
JS_URL = _asset_url("js")
PAGE = web.RequestKey("page") if hasattr(web, "RequestKey") else "page"
# Chromium needs both documents to opt in before the first render, even on a cold CSS cache.
_TRANSITION = "@view-transition { navigation: auto; }"
_STYLE_HASH = b64encode(sha256(_TRANSITION.encode()).digest()).decode()
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": f"default-src 'none'; script-src 'self'; style-src 'self' 'sha256-{_STYLE_HASH}'; font-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
_ICONS = {
    "agents": "M9 3v5m6-5v5M5 8h14v4a7 7 0 0 1-14 0ZM12 19v3",
    "tasks": "M9 5h12M9 12h12M9 19h12M2 5l1.5 1.5L6 3.5M2 12l1.5 1.5 2.5-3M2 19l1.5 1.5 2.5-3",
    "reports": "M4 20V10h3v10zM11 20V4h3v16zM18 20v-7h3v7z",
    "knowledge": "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
    "team": "M15 20v-2a6 5 0 0 0-12 0v2M12.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M16 4a3.5 3.5 0 0 1 0 6.5M17 14q4 1 4 6",
    "projects": "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20",
    "import": "M3 15v4q0 2 2 2h14q2 0 2-2v-4M12 16V3M6 9l6-6 6 6",
    "plus": "M5 12h14M12 5v14", "menu": "M3 5h18M3 12h18M3 19h18",
    "arrow": "M9 5l7 7-7 7", "back": "M20 12H4M11 5l-7 7 7 7",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
    "list": "M8 5h13M8 12h13M8 19h13M3 5h.2M3 12h.2M3 19h.2",
    "board": "M3 4h4v15H3zM10 4h4v10h-4zM17 4h4v12h-4z",
    "time": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
    "filter": "M3 7h3M10 7h11M3 17h11M18 17h3M10 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "branch": "M5 4v9q0 3 3 3h12m-5-5 5 5-5 5",
    "file": "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h5",
    "calendar": "M3 6h18v15H3zM7 3v5M17 3v5M3 11h18",
}
NAV = {"tasks": "Задачи", "reports": "Отчёты", "knowledge": "База знаний",
       "team": "Команда", "import": "Импорт", "agents": "Агенты ИИ", "projects": "Проекты"}
SOURCES = {"cursor": "Cursor", "codex": "Codex", "opencode": "OpenCode", "manual": "Вручную"}


def icon(key):
    return f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{_ICONS[key]}"/></svg>'


def url(path, **values):
    query = urlencode({key: value for key, value in values.items() if value})
    return f"{path}?{query}" if query else path


def option(value, label, selected):
    active = " selected" if value == selected else ""
    return f'<option value="{escape(value)}"{active}>{escape(label)}</option>'


def message(text, *, error=False):
    style, role = ("error", "alert") if error else ("success", "status")
    return f'<p class="notice {style}" role="{role}">{escape(text)}</p>'


def duration(minutes):
    hours, rest = divmod(minutes, 60)
    return " ".join(filter(None, (f"{hours} ч" if hours else "", f"{rest} мин" if rest else ""))) or "0 мин"


def person(name, short=False):
    parts = name.split()
    initials = "".join(s[0].upper() for s in parts[:2])
    if short and len(parts) > 1:
        name = f"{parts[0]} {parts[-1][0]}."
    color = sum(map(ord, initials)) % 6
    return f'<span class="person"><span aria-hidden="true" class="avatar c{color}">{escape(initials)}</span>{escape(name)}</span>'


def marker(project):
    return f'<i aria-hidden="true" class="mark c{project["id"] % 6}"></i>'


def action(path, label, symbol="plus", secondary=False):
    return f'<a class="button{" secondary" if secondary else ""}" href="{escape(path)}">{icon(symbol)}{escape(label)}</a>'


def result_details(text):
    blocks = []
    for part in text.strip().split("\n\n"):
        label, separator, value = part.partition(" — ")
        if separator and label in {"Цель", "Изменения", "Проверка", "Следующий шаг", "Проверки и следующие шаги"}:
            blocks.append(f'<p><strong>{label}</strong>{escape(value)}</p>')
        else:
            blocks.append(f'<p>{escape(part)}</p>')
    return "".join(blocks)


class Page:
    def __init__(self, team, login, csrf):
        self.members = team.members()
        self.projects = team.projects()
        self.pending = team.rows("SELECT count(*) AS n FROM pending_work WHERE login=?", login)[0]["n"]
        self.login = login
        self.admin = bool(self.members[login]["admin"] and self.members[login]["active"])
        self.csrf = csrf
        self.hidden = f'<input type="hidden" name="csrf" value="{csrf}">'

    def project_options(self, selected):
        return "".join(option(name, name, selected) for name in self.projects)

    def member_options(self, selected, active=False):
        return "".join(option(key, m["name"] + ("" if m["active"] else " (заблокирован)"), selected)
                       for key, m in self.members.items() if not active or m["active"] or key == selected)

    def render(self, section, heading, content, *, action="", back=None, status=200, project=""):
        nav = []
        for key, name in NAV.items():
            current = ' aria-current="page"' if key == section else ""
            if key == "import" and self.pending:
                name += f" · {self.pending}"
            if key == "projects":
                nav.append('<hr>')
            nav.append(f'<a href="/{key}"{current}>{icon(key)}{name}</a>')
        for name, info in list(self.projects.items())[:10]:
            current = ' aria-current="true"' if name == project else ""
            link = url("/tasks", project=name)
            nav.append(f'<a class="nav-project" href="{escape(link)}"{current}>{marker(info)}{escape(name)}</a>')
        breadcrumb = f'<a class="back" href="{escape(back[0])}">{icon("back")}{escape(back[1])}</a>' if back else ""
        title = escape(heading)
        account = person(self.members[self.login]["name"], True)
        html = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>{_TRANSITION}</style><link rel="icon" href="/assets/flowci.svg"><title>{title} · FlowCI</title><link rel="stylesheet" href="{CSS_URL}">
<script src="{JS_URL}" defer blocking="render"></script></head>
<body><a class="skip" href="#content">К содержимому</a><div class="workspace">
<aside class="rail"><div class="rail-content"><a class="brand" href="/tasks"><svg aria-hidden="true" viewBox="0 0 32 32">
<path fill="#88dcc1" d="M1 11 8 3h24l-7 8Z"/><path fill="#00a676" d="m1 21 7-8h16l-7 8Z"/>
<path fill="#88dcc1" d="m1 31 7-8h7l-7 8Z"/></svg>Flow<span>CI</span></a>
<button class="nav-toggle" aria-label="Разделы" aria-controls="sections" aria-expanded="false">{icon("menu")}</button>
<nav id="sections" aria-label="Разделы FlowCI">{"".join(nav)}</nav>
<a class="account" href="/account" aria-label="Профиль · {escape(self.login)}">{account}{icon("arrow")}</a></div></aside>
<main id="content" class="work"><div class="sheet">{breadcrumb}
<header class="page-heading"><h1>{title}</h1>{action}</header>{content}</div></main>
</div></body></html>'''
        return web.Response(text=html, status=status, content_type="text/html", headers=HEADERS)

    def missing(self, section, text):
        return self.render(section, NAV[section], message(text, error=True), status=404,
                           back=(f"/{section}", f"В раздел «{NAV[section]}»"))

    def history(self, logs):
        rows = []
        for row in logs:
            task = row["task"]
            link = f'<a href="/tasks/{task}">#{task}</a>' if task else ""
            project = self.projects[row["project"]]
            source = SOURCES[row["source"]]
            doc = f'<a href="/knowledge/project/{project["id"]}">{escape(row["topic"])}</a>' if row["topic"] else ""
            result, _, details = row["result"].partition("\n")
            body = f'<div class="document-text">{escape(result)}</div>'
            if details.strip():
                body += f'''<details class="evidence"><summary>Подробности</summary>
                    <div class="document-text">{result_details(details)}</div></details>'''
            rows.append(f'''<li class="log"><div><div class="meta">{date.fromisoformat(row["day"]):%d.%m.%Y}
            · {escape(self.members[row["login"]]["name"])} · {source} · {escape(row["project"])} {link}</div>
            {body}{doc}</div><b>{duration(row["minutes"])}</b></li>''')
        return '<ul class="plain">' + "".join(rows) + '</ul>' if rows else '<p class="empty">Записей пока нет.</p>'
