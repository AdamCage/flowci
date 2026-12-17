"""One-use loopback wizard shared by the Windows and macOS launchers."""
from base64 import b64encode
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import shutil
import signal
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import project_setup as setup
import worklog


def data_url(name, mime):
    payload = b64encode((HERE / name).read_bytes()).decode("ascii")
    return f"data:{mime};base64,{payload}"


def appearance():
    # The last POST is the final request before shutdown. No page depends on
    # a running server for its stylesheet, logo, favicon or fonts.
    css = (HERE / "webui.css").read_text(encoding="utf-8")
    for alphabet in ("latin", "cyrillic"):
        name = f"manrope-{alphabet}.woff2"
        css = css.replace("/assets/" + name, data_url(name, "font/woff2"))
    return css, data_url("flowci.svg", "image/svg+xml")


def open_window(url):
    if sys.platform == "win32":
        for browser in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                base = os.environ.get(key)
                if base and (Path(base) / browser).is_file():
                    try:
                        subprocess.Popen([str(Path(base) / browser), "--app=" + url, "--window-size=680,820"])
                        return
                    except OSError:
                        continue
        os.startfile(url)
    elif not webbrowser.open(url):
        raise OSError("Не удалось открыть мастер FlowCI.")


def mac_python():
    return Path.home()/".flowci"/"runtime"/("python-3.12.16-"+platform.machine())/"bin/python3.12"


def install_runtime():
    target = mac_python().parent.parent
    if target.resolve() != target:
        raise ValueError("Проверьте папку Python в домашнем каталоге.")
    if not target.exists():
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            folder = Path(temp)/"python"
            shutil.copytree(Path(sys.executable).parent.parent, folder, symlinks=True)
            folder.rename(target)
    if not mac_python().is_file():
        raise ValueError("Проверьте установку Python в папке FlowCI.")


class Wizard(HTTPServer):
    def __init__(self, profile):
        super().__init__(("127.0.0.1", 0), Handler)
        self.css, self.logo = appearance()
        self.profile = profile
        self.host = "127.0.0.1:" + str(self.server_port)
        self.path = "/" + secrets.token_urlsafe(32)
        self.root = Path.home().resolve() if profile["scope"] == "global" else None
        self.done = False
        self.timeout = 1
        self.changes = None

    def get_request(self):
        sock, client = super().get_request()
        sock.settimeout(2)
        return sock, client

    def review(self):
        if not self.root:
            raise ValueError("Сначала выберите папку проекта.")
        self.changes = setup.plan(self.root, self.profile, mac_python() if sys.platform == "darwin" else None)
        files = sorted(str(path.relative_to(self.root)) for path in self.changes if "runtime" not in path.parts)
        if sys.platform == "darwin" and not mac_python().exists():
            files.append(str(mac_python().parent.parent))
        elif any("runtime" in p.parts for p in self.changes):
            files.append("Python для FlowCI")
        if self.profile["mode"] == "online":
            files.append("Личное подключение в ~/.flowci/connections")
        return files

    def commit(self, data):
        if not self.root or self.changes is None:
            raise ValueError("Проверьте список файлов перед установкой.")
        if self.profile["mode"] == "online":
            url = data.get("url", "").strip().rstrip("/")
            address = urlsplit(url)
            if (address.scheme not in ("https", "http") or not address.hostname or address.username is not None
                    or address.query or address.fragment or any(c.isspace() for c in url)):
                raise ValueError("Проверьте адрес сервера.")
            token = data.get("token", "").strip()
            if not token:
                raise ValueError("Вставьте ключ из профиля FlowCI.")
            path = worklog.connection_path(self.root, self.profile["login"], self.profile["scope"] == "global")
            if path.resolve() != path or (self.profile["scope"] != "global" and path.is_relative_to(self.root)):
                raise ValueError("Для ключа нужна личная папка вне проекта.")
            config = dict(FLOWCI_URL=url, FLOWCI_WORK_TOKEN=token)
            worklog.fetch_catalog(config, self.profile["login"])
            self.changes[path] = (path.read_bytes() if path.exists() else None, worklog.pretty(config).encode())
        if sys.platform == "darwin":
            install_runtime()
        setup.apply(self.changes)
        self.done = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, raw, nonce):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", f"default-src 'none'; style-src 'nonce-{nonce}'; img-src data:; font-src data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.send_error(403)
        if self.path == self.server.path:
            return self.render()
        self.send_error(404)

    def do_POST(self):
        s = self.server
        if (self.path != s.path or self.headers.get("Host") != s.host
                or self.headers.get("Origin") != "http://" + s.host
                or self.headers.get_content_type() != "application/x-www-form-urlencoded"):
            return self.send_error(403)
        size = self.headers.get("Content-Length", "")
        if not size.isdigit() or len(size)>5 or int(size)>8192:
            return self.send_error(413)
        data = {k:v[0] for k,v in parse_qs(self.rfile.read(int(size)).decode("utf-8","replace")).items()}
        try:
            if "cancel" in data:
                s.done = True
                return self.render(finished="Установка отменена")
            if "choose" in data and s.profile["scope"] == "project":
                folder = setup.choose_folder()
                if folder:
                    root = Path(folder).resolve()
                    if not root.is_dir() or root in (HERE, Path.home(), Path(root.anchor)):
                        raise ValueError("Выберите корневую папку проекта.")
                    s.root, s.changes = root, None
            elif "install" in data:
                s.commit(data)
                return self.render(finished="Агент подключён")
        except (ValueError, OSError) as exc:
            return self.render(str(exc))
        self.render()

    def render(self, error="", finished=""):
        s = self.server
        profile = s.profile
        online = profile["mode"] == "online"
        mode = "Автоотправка в рабочей сети" if online else "Личный компьютер · локальный JSON"
        editors = {"all":"Cursor, Codex и OpenCode", "codex":"Codex", "cursor":"Cursor", "opencode":"OpenCode"}
        title = finished or "Подключение агента"
        nonce = secrets.token_urlsafe(24)
        body = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>{title} · FlowCI</title><link rel="icon" href="{s.logo}">
        <style nonce="{nonce}">{s.css}</style></head><body class="signin">
        <main class="signin-main wizard"><div class="wordmark"><img width="42" height="42" alt="" src="{s.logo}">Flow<span>CI</span></div>
        <h1>{title}</h1>"""
        if finished:
            if finished == "Агент подключён":
                body += "<p>Откройте новую сессию в редакторе и разрешите запуск хука FlowCI, если появится запрос.</p>"
                body += "<p>После первой задачи проверьте раздел «Отчёты».</p>" if online else "<p>В конце дня попросите агента подготовить файл для FlowCI.</p>"
            body += "<p>Теперь можно закрыть окно.</p>"
        else:
            body += f"""<p>{escape(profile['login'])} · {editors[profile['agent']]}</p>
            <form method="post" class="edit-form"><section><strong>{escape(profile["project"] or "Все текущие и будущие проекты")}</strong><p>{mode}</p></section>"""
            if profile["scope"] == "project":
                body += '<button name="choose" value="1" formnovalidate class="button secondary">Выбрать папку проекта</button>'
            ready = False
            if s.root:
                try:
                    files = s.review()
                    ready = True
                    body += f'<details><summary>Изменения на компьютере · {len(files)}</summary><p>{escape(str(s.root))}</p>'
                    body += "<ul>" + "".join(f"<li>{escape(f)}</li>" for f in files) + "</ul></details>"
                except (ValueError, OSError) as exc:
                    error = str(exc)
            if error:
                body += f'<div role="alert" class="notice error">{escape(error)}</div>'
            if online and ready:
                body += f"""<label>Адрес FlowCI<input name="url" type="url" value="{escape(profile["url"])}" required></label>
                <label>Личный ключ агента<input name="token" type="password" autocomplete="off" required>
                <small>Ключ из профиля FlowCI будет сохранён вне репозитория.</small></label>"""
            body += '<div class="actions">'
            if ready:
                body += '<button name="install" value="1" class="button">Установить</button>'
            body += '<button class="button secondary" name="cancel" value="1" formnovalidate>Отмена</button></div></form>'
        self.send((body+"</main></body></html>").encode(), nonce)


if __name__ == "__main__":
    source = Path(sys.argv[1]) if len(sys.argv)>1 else HERE/"profile.json"
    profile = json.loads(source.read_text(encoding="utf-8"))
    if not re.fullmatch(worklog.LOGIN, profile["login"]):
        raise ValueError("Проверьте имя пользователя.")
    with Wizard(profile) as wizard:
        end = time.monotonic() + 900
        url = "http://" + wizard.host + wizard.path
        if sys.argv[2:] == ["--embedded"]:
            # Finish any active file writes before the parent removes the runtime.
            signal.signal(signal.SIGTERM, lambda *_: setattr(wizard, "done", True))
            print(url, flush=True)
        else:
            open_window(url)
        while not wizard.done and time.monotonic() < end:
            wizard.handle_request()
        if not wizard.done:
            sys.exit(2)
