"""Form authentication for browsers. Sessions are independent from API keys."""
import asyncio
import hmac
import re
import secrets
from html import escape
from urllib.parse import urlsplit

from aiohttp import web

from flowci.components import HEADERS, _TRANSITION, message
from flowci.workspace import digest

COOKIE = "flowci_session"
LIFETIME = 12 * 60 * 60


def session_login(team, token):
    if not token:
        return None
    rows = team.rows("""SELECT login FROM web_sessions JOIN members USING(login)
                        WHERE active=1 AND expires>unixepoch() AND hash=?""", digest(token))
    return rows[0]["login"] if rows else None


def destination(value):
    if not re.match(r"^/[a-zA-Z0-9/-]*(?:\?[^\s\\#]*)?$", value) or value.startswith("//"):
        return "/tasks"
    return value if urlsplit(value).path not in ("/login", "/logout") else "/tasks"


def logout(request, team):
    with team.connection(True) as db:
        db.execute("DELETE FROM web_sessions WHERE hash=?", (digest(request.cookies.get(COOKIE, "")),))
    response = web.HTTPSeeOther("/login", headers=HEADERS)
    response.del_cookie(COOKIE, path="/")
    raise response


async def login(request, team, limit):
    error = ""
    user = ""
    nonce = request.cookies.get("flowci_signin", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", nonce):
        nonce = secrets.token_urlsafe(32)
    target = destination(request.query.get("next", "/tasks"))
    if request.method == "POST":
        data = await request.post()
        if not hmac.compare_digest(str(data.get("csrf", "")).encode(), nonce.encode()):
            raise web.HTTPForbidden()
        target = destination(str(data.get("next", "/tasks")))
        user = str(data.get("login", "")).strip()
        password = str(data.get("password", ""))
        async with limit:
            previous = team.rows("SELECT password FROM members WHERE login=? AND active=1", user)
            valid = await asyncio.to_thread(team.authenticate, user, password)
        if previous and valid:
            token = secrets.token_urlsafe(32)
            with team.connection(True) as db:
                db.execute("DELETE FROM web_sessions WHERE expires<=unixepoch() OR hash=?",
                           (digest(request.cookies.get(COOKIE, "")),))
                changed = db.execute("""INSERT INTO web_sessions SELECT ?, login, unixepoch()+?
                    FROM members WHERE active=1 AND login=? AND password IS ?""",
                    (digest(token), LIFETIME, user, previous[0]["password"]))
                if not changed.rowcount:
                    raise web.HTTPForbidden()
            response = web.HTTPSeeOther(target, headers=HEADERS)
            response.set_cookie(COOKIE, token, httponly=True, secure=request.secure, samesite="Lax",
                                max_age=LIFETIME, path="/")
            response.del_cookie("flowci_signin")
            raise response
        error = message("Не удалось войти. Проверьте логин и пароль или обратитесь к администратору.", error=True)
    html = f'''<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>{_TRANSITION}</style><title>Вход · FlowCI</title><link rel="icon" href="/assets/flowci.svg">
    <link rel="stylesheet" href="/assets/flowci.css"></head>
    <body class="signin"><main class="signin-main">
    <div class="wordmark"><img width="42" height="42" alt="" src="/assets/flowci.svg">Flow<span>CI</span></div>
    <h1>Вход в FlowCI</h1>{error}
    <form method="post" class="edit-form" action="/login">
    <input type="hidden" name="csrf" value="{nonce}"><input type="hidden" name="next" value="{escape(target)}">
    <label>Логин<input name="login" value="{escape(user)}" required autocomplete="username" autocapitalize="none" autofocus></label>
    <label>Пароль<input name="password" type="password" autocomplete="current-password" required></label>
    <button class="button">Войти</button></form>
    <p>Если у вас ещё нет учётной записи, обратитесь к администратору команды.</p>
    </main></body></html>'''
    response = web.Response(text=html, status=401 if error else 200, content_type="text/html", headers=HEADERS)
    response.set_cookie("flowci_signin", nonce, httponly=True, secure=request.secure, samesite="Strict", path="/")
    return response
