import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from flowci import worklog
from flowci.bookstack import BookStackError
from flowci.config import load_settings
from flowci.ingest import create_app
from flowci.store import Store
from flowci.teamweb import period
from flowci.vikunja import Task, VikunjaClient
from flowci.webui import FlowCIWeb

ADMIN = {"Authorization": "Basic " + base64.b64encode(b"flowci:test-password").decode()}
MEMBER = {"Authorization": "Basic " + base64.b64encode(b"ira:member-password").decode()}


@pytest.fixture
async def webapp(tmp_path):
    settings = replace(load_settings(), flowci_web_password="test-password", flowci_web_host="flow.example")
    store = Store(tmp_path / "test.db")
    tasks = AsyncMock(spec=VikunjaClient)
    tasks.list_tasks.return_value = [Task(12, "Задача"), Task(13, "Дочерняя")]
    tasks.get_project_task.side_effect = lambda i: next((t for t in tasks.list_tasks.return_value if t.id == i), None)
    ui = FlowCIWeb(settings, tasks, store, None)
    async with TestClient(TestServer(create_app(None, "ingest", configure_ui=ui.register))) as client:
        yield client, ui, tasks
    store.close()


def field(html, key):
    return re.search(f'name="{key}" value="([^"]*)"', html)[1]


async def csrf(client, path="/team", headers=ADMIN):
    return field(await (await client.get(path, headers=headers)).text(), "csrf")


def item(key="key1", **changes):
    return dict(id=key, date="2026-12-14", minutes=45, source="codex", result="Готово") | changes


async def test_accounts_roles_revocation_and_web_host(webapp):
    client, ui, tasks = webapp
    assert (await client.get("/reports")).status == 401
    assert (await client.get("/team", headers={**ADMIN, "Host": "flow.example"})).status == 200
    assert (await client.get("/team", headers={**ADMIN, "Host": "other.example"})).status == 403
    create = dict(login="ira", name="Ирина", password="member-password", create="1", csrf=await csrf(client))
    assert (await client.post("/team", headers=ADMIN, data=create)).status == 200
    team = await (await client.get("/team", headers=MEMBER)).text()
    assert "Ирина" in team and "Создать учётную запись" not in team
    member_csrf = await csrf(client, "/account", MEMBER)
    assert (await client.post("/team", headers=MEMBER, data=create | {"csrf": member_csrf})).status == 403
    assert (await client.post("/projects", headers=MEMBER, data=create)).status == 403
    token = ui._team.rotate_token("ira")
    assert ui._team.token_owner(token) == "ira"
    disable = dict(login="ira", name="Ирина", csrf=create["csrf"])
    await client.post("/team", headers=ADMIN, data=disable)
    assert (await client.get("/reports", headers=MEMBER)).status == 401
    assert ui._team.token_owner(token) is None


async def test_worklog_contract_atomic_and_scoped(webapp):
    client, ui, tasks = webapp
    headers = {"Authorization": "Bearer " + ui._team.rotate_token("flowci")}
    data = worklog.pack("flowci", [item(task_id=12)])
    assert (await client.post("/v1/worklogs", data=data, headers={"Authorization": "Bearer ingest"})).status == 401
    assert (await client.post("/v1/events", data=data, headers=headers)).status == 401
    assert (await client.post("/v1/worklogs", data=worklog.pack("ira", [item()]), headers=headers)).status == 422
    for bad in (b"{}", b"{", b'{"format":"flowci.work/1","login":"flowci","entries":[[]]}',
                worklog.pack("flowci", [item("valid"), item(task_id=999)])):
        assert (await client.post("/v1/worklogs", data=bad, headers=headers)).status == 422
    assert not ui._team.logs()
    first = await client.post("/v1/worklogs", data=data, headers=headers)
    assert await first.json() == {"ok": True, "added": 1, "duplicates": 0}
    assert (await (await client.post("/v1/worklogs", data=data, headers=headers)).json())["duplicates"] == 1
    conflict = worklog.pack("flowci", [item("new"), item(task_id=12, minutes=33)])
    assert (await client.post("/v1/worklogs", data=conflict, headers=headers)).status == 422
    assert len(ui._team.logs()) == 1
    tasks.update_task.assert_not_awaited()


async def test_import_preview_commit_search_and_version_history(webapp):
    client, ui, tasks = webapp
    token = await csrf(client, "/import")
    form = FormData()
    form.add_field("csrf", token)
    entries = [item(topic="Запуск", documentation="Версия 1"), item("k2", topic="Запуск",
                    documentation="Проверка <script>", source="opencode", task_id=12)]
    form.add_field("file", worklog.pack("flowci", entries), filename="flow.json")
    response = await client.post("/import", data=form, headers=ADMIN)
    html = await response.text()
    assert "1 ч 30 мин" in html and "Проверка &lt;script&gt;" in html
    assert ui._team.logs() == []
    commit = dict(csrf=token, payload=field(html, "payload"))
    for _ in range(2):
        assert (await client.post("/import", headers=ADMIN, data=commit)).status == 200
    assert len(ui._team.logs()) == 2
    ui._bookstack = AsyncMock()
    ui._bookstack.search.side_effect = BookStackError("Недоступен")
    search = await (await client.get("/knowledge?q=проверка", headers=ADMIN)).text()
    assert "/knowledge/project/1" in search and "Недоступен" in search
    document = await (await client.get("/knowledge/project/1", headers=ADMIN)).text()
    assert document.index("Проверка &lt;script&gt;") < document.index("Предыдущие версии") < document.index("Версия 1")
    assert 'href="/tasks/12"' in document
    edit = dict(previous=field(document, "previous"), overview="Описание вручную", csrf=token)
    assert (await client.post("/knowledge/project/1", headers=ADMIN, data=edit)).status == 200
    assert (await client.post("/knowledge/project/1", headers=ADMIN, data=edit)).status == 409


async def test_reports_dates_users_and_projects(webapp):
    client, ui, _ = webapp
    today = date(2026, 12, 14)
    assert period({"period": "today"}, today) == (today, today)
    assert period({"period": "week"}, today) == (today, date(2026, 12, 20))
    assert period({"period": "month"}, today) == (date(2026, 12, 1), date(2026, 12, 31))
    ui._team.save_member("ira", "Ирина", "member-password", create=True)
    ui._team.save_project("API", "")
    ui._team.record("flowci", [worklog.validate(item())], set())
    ui._team.record("ira", [worklog.validate(item("b", project="API", minutes=25)),
                            worklog.validate(item("c", date="2026-12-15", minutes=100))], set())
    link = "/reports?period=custom&start=2026-12-14&end=2026-12-14"
    assert "1 ч 10 мин" in await (await client.get(link, headers=MEMBER)).text()
    assert "25 мин" in await (await client.get(link+"&login=ira", headers=ADMIN)).text()
    assert "Записей 0" in await (await client.get(link+"&project=API&login=flowci", headers=ADMIN)).text()
    assert (await client.get("/reports?period=custom&start=2026-12-18&end=2026-12-01", headers=ADMIN)).status == 422


async def test_binding_cycles_authorization_and_filter_priority(webapp):
    client, ui, tasks = webapp
    ui._team.save_project("Сервис", "")
    ui._team.assign(12, "Сервис", "", None)
    link = "/tasks/13?priority=2&scope=mine"
    html = await (await client.get(link, headers=ADMIN)).text()
    assert html.count('name="priority"') == 1
    data = dict(csrf=field(html, "csrf"), revision=field(html, "revision"), system="Сервис",
                assignee="flowci", parent="12", title="Дочерняя", status="Нужно сделать", priority="4")
    tasks.update_task.return_value = Task(13, "Дочерняя", labels=["Нужно сделать"], priority=4)
    response = await client.post(link, headers=ADMIN, data=data, allow_redirects=False)
    assert response.status == 303 and "priority=2" in response.headers["Location"]
    assert ui._team.assignments()[13] == ("Сервис", "flowci", 12)
    assert tasks.update_task.await_args.kwargs["priority"] == 4
    with pytest.raises(ValueError):
        ui._team.assign(12, "Сервис", "", 13)
    with pytest.raises(ValueError):
        ui._team.assign(12, "FlowCI", "", None)
    assert (await client.post(link, headers=ADMIN, data=data)).status == 409
    partial = await (await client.get("/tasks?scope=mine", headers=ADMIN)).text()
    assert "Дочерняя" in partial and 'data-id="12"' not in partial


@pytest.mark.parametrize("changes", [dict(minutes=True), dict(minutes=0), dict(date="bad"), dict(source="other"),
                                     dict(documentation="текст"), dict(task_id=-1), dict(result=" ")])
def test_bad_entry(changes):
    with pytest.raises(ValueError):
        worklog.validate(item(**changes))


async def test_standalone_client_online_and_offline(webapp, tmp_path):
    client, ui, _ = webapp
    source = tmp_path / "worklog.py"
    shutil.copyfile(worklog.__file__, source)
    env = dict(PATH=os.environ["PATH"], FLOWCI_LOGIN="flowci", FLOWCI_JOURNAL=str(tmp_path / "offline"))

    async def execute(*args, expected=0):
        proc = await asyncio.to_thread(subprocess.run, [sys.executable, source, "--json", *args],
                                       cwd=tmp_path, env=env, capture_output=True, text=True)
        assert proc.returncode == expected, proc.stderr + proc.stdout
        return json.loads(proc.stdout)

    (tmp_path / "AGENTS.md").write_text("Старые инструкции", encoding="utf-8")
    await execute("init")
    await execute("init")
    rules = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert rules.startswith("Старые инструкции") and rules.count("## Результаты работы FlowCI") == 1
    for agent in ("cursor", "codex", "opencode"):
        assert (await execute("add", "--source", agent, "--minutes", "12", "--result", "Проверено"))["ok"]
    assert (await execute("export", "--output", "daily.json"))["count"] == 3
    token = ui._team.rotate_token("flowci")
    env.update(FLOWCI_WORK_TOKEN=token, FLOWCI_URL=str(client.make_url("/")))
    assert (await execute("sync"))["added"] == 3
    assert (await execute("sync"))["duplicates"] == 3
    assert (await execute("add", "--source", "codex", "--minutes", "5", "--result", "Ещё"))["added"] == 1
    assert (await execute("export", "--output", "daily2.json"))["count"] == 4
    assert token not in (tmp_path / "daily2.json").read_text()
    assert not (await execute("add", "--source", "codex", "--minutes", "0", "--result", "x", expected=1))["ok"]


async def test_board_can_move_but_not_complete(webapp):
    client, ui, tasks = webapp
    board = await (await client.get("/tasks?view=board", headers=ADMIN)).text()
    data = dict(csrf=field(board, "csrf"), revision=field(board, "revision"))
    path = "/tasks/12?view=board"
    assert (await client.post(path, headers=ADMIN, data=data | {"move": "Завершено"})).status == 422
    tasks.update_task.assert_not_awaited()
    tasks.update_task.return_value = Task(12, "Задача", labels=["В работе"])
    response = await client.post(path, headers=ADMIN, data=data | {"move": "В работе"}, allow_redirects=False)
    assert response.status == 303 and response.headers["Location"] == "/tasks?view=board"
    assert "done" not in tasks.update_task.await_args.kwargs


async def test_hook_to_report(webapp, tmp_path):
    client, ui, _ = webapp
    ui._team.save_member("ira", "Ирина", "member-password", create=True)
    assert (await client.get("/agents")).status == 401
    assert (await client.get("/worklog.py")).status == 401
    page = await (await client.get("/agents", headers=MEMBER)).text()
    assert 'data-login="ira"' in page and "Скачать установщик" in page
    assert "Для существующих интеграций" not in page and "showDirectoryPicker" not in page
    root = tmp_path / "Проект с пробелами"
    root.mkdir()
    script = root / "worklog.py"
    script.write_bytes(await (await client.get("/worklog.py", headers=ADMIN)).read())
    env = dict(HOME=str(tmp_path), USERPROFILE=str(tmp_path), PATH=os.environ["PATH"],
               FLOWCI_URL=str(client.make_url("/")), FLOWCI_WORK_TOKEN=ui._team.rotate_token("flowci"))

    async def run(*args, expected=0, payload=""):
        proc = await asyncio.to_thread(subprocess.run, [sys.executable, script, "--json", *args],
                                       cwd=root, env=env, input=payload, text=True, capture_output=True)
        assert proc.returncode == expected, proc.stderr + proc.stdout
        return json.loads(proc.stdout)

    old = root / ".cursor" / "hooks.json"
    old.parent.mkdir()
    old.write_text('{"hooks":{"stop":[{"command":"existing"}]}}')
    (root / "AGENTS.md").write_text("Действующие инструкции")
    await run("init")
    for _ in range(2):
        await run("--login", "flowci", "setup", "--agent", "all", "--project", "FlowCI")
    rules = (root / "AGENTS.md").read_text()
    assert rules.startswith("Действующие инструкции") and rules.count("## Результаты работы FlowCI") == 1
    assert "finish --id" in rules and "--json add" not in rules
    hooks = json.loads(old.read_text())["hooks"]
    assert len(hooks["stop"]) == 2 and hooks["stop"][0]["command"] == "existing"
    assert len(json.loads((root / ".codex/hooks.json").read_text())["hooks"]["PostToolUse"]) == 1
    assert "execute.after" in (root / ".opencode/plugins/flowci.js").read_text()
    for agent in ("cursor", "codex", "opencode"):
        event = {"conversation_id" if agent == "cursor" else "session_id": "private",
                 "tool_name": "apply_patch", "last_assistant_message": "private", "tool_input": "private"}
        assert await run("hook", "--source", agent, payload=json.dumps(event)) == {}
    assert await run("hook", "--source", "codex", payload="bad") == {}
    sessions = (await run("journal"))["sessions"]
    assert len(sessions) == 3 and all(s["counts"]["edit"] == 1 for s in sessions)
    assert all("private" not in path.read_text() for path in tmp_path.rglob("*.jsonl"))
    note = await run("note", "--source", "cursor", "--minutes", "23", "--facts", "Черновик", "--task", "12")
    assert not (await run("export", expected=1))["ok"]
    basic = ("finish", "--id", note["id"], "--result", "Кнопка доступна", "--checks", "Проверено")
    assert not (await run(*basic, expected=1))["ok"]
    for _ in range(2):
        await run(*basic, "--goal", "Доступность", "--changes", "Фокус", "--next", "Проверить Safari",
                  "--topic", "Навигация", "--documentation", "Нажмите Tab")
    result = (await run("journal"))["notes"][0]
    assert result["minutes"] == 23 and "Проверить Safari" in result["result"]
    assert not ui._team.logs()
    assert (await run("export", "--output", "result.json"))["count"] == 1
    raw = (root / "result.json").read_text()
    assert "Черновик" not in raw and "private" not in raw and "Нажмите Tab" in raw
    assert (await run("sync"))["added"] == 1
    assert (await run("sync"))["duplicates"] == 1
    assert ui._team.logs()[0]["minutes"] == 23
    page = await (await client.get("/reports", headers=ADMIN)).text()
    assert "Кнопка доступна" in page and "Подробности" in page and "Проверить Safari" in page
    await run("--login", "flowci", "setup", "--agent", "codex", "--project", "FlowCI", "--style", "brief")
    note2 = await run("note", "--source", "codex", "--minutes", "3", "--facts", "Проверка")
    assert (await run("finish", "--id", note2["id"], "--result", "Итог", "--checks", "Тест"))["ok"]
    assert len(ui._team.logs()) == 1


async def test_offline_installer_and_project_chat_export(webapp, tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    client, ui, _ = webapp
    ui._team.save_member("ira", "Ирина", "member-password", create=True)
    name = 'API "v2" <script>'
    ui._team.save_project(name, "")
    request = dict(project=name, offline="1", agent="all", style="brief", platform="mac")
    assert (await client.get("/agents", params=request)).status == 401
    assert (await client.get("/agents?project=missing&offline=1", headers=MEMBER)).status == 404
    assert (await client.get("/agents", params=request | {"platform":"invalid"}, headers=MEMBER)).status == 422
    response = await client.get("/agents", params=request, headers=MEMBER)
    assert response.status == 200 and "attachment" in response.headers["Content-Disposition"]
    assert response.content_type == "application/zip"
    with ZipFile(BytesIO(await response.read())) as archive:
        assert archive.getinfo("FlowCI-setup/FlowCI.command").external_attr >> 16 & 0o111
        assert b"member-password" not in archive.read("FlowCI-setup/profile.json")
        archive.extractall(tmp_path)
    root = tmp_path / "Проект с пробелами"
    (root / ".cursor").mkdir(parents=True)
    (root / "AGENTS.md").write_text("Правила проекта", encoding="utf-8")
    (root / ".cursor/hooks.json").write_text('{"hooks":{"stop":[{"command":"existing"}]}}')
    setup = tmp_path / "FlowCI-setup"
    local = root / ".flowci/local"
    install = """import json, sys, install
from pathlib import Path
profile=json.loads(Path("profile.json").read_text(encoding="utf-8"))
root=Path(sys.argv[1]).resolve()
install.apply(install.plan(root,profile))
assert not install.plan(root,profile)
"""
    subprocess.run([sys.executable, "-c", install, str(root)], cwd=setup, check=True)
    assert (root / "AGENTS.md").read_text(encoding="utf-8").startswith("Правила проекта")
    assert "export --chat" in (root / ".agents/skills/flowci-report/SKILL.md").read_text(encoding="utf-8")
    assert json.loads((local / "settings.json").read_text(encoding="utf-8"))["project"] == name
    assert json.loads((root / ".cursor/hooks.json").read_text())["hooks"]["stop"][0]["command"] == "existing"
    assert (root / ".codex/hooks.json").is_file() and (root / ".opencode/plugins/flowci.js").is_file()
    env = dict(PATH=os.environ["PATH"], HOME=str(tmp_path), USERPROFILE=str(tmp_path))

    async def execute(*args, expected=0, payload=""):
        proc = await asyncio.to_thread(subprocess.run, [sys.executable, ".flowci/local/worklog.py", "--json", *args],
                                       cwd=root, env=env, input=payload, text=True, capture_output=True)
        assert proc.returncode == expected, proc.stderr + proc.stdout
        return json.loads(proc.stdout)

    await execute("hook", "--source", "codex", payload='{"session_id":"local","tool_name":"apply_patch"}')
    assert (await execute("journal"))["sessions"][0]["counts"] == {"edit": 1}
    await execute("add", "--project", "FlowCI", "--minutes", "45", "--result", "Other project", "--source", "cursor")
    await execute("export", "--chat", expected=1)
    note = await execute("note", "--minutes", "17", "--facts", "private draft", "--source", "codex")
    await execute("export", "--chat", expected=1)
    await execute("finish", "--id", note["id"], "--result", "Изменения", "--checks", "Проверка")
    report = await execute("export", "--chat")
    assert report["count"] == 1 and report["minutes"] == 17 and report["project"] == name
    assert report == await execute("export", "--chat")
    path = Path(report["file"])
    assert path.is_absolute() and path.parent == root.resolve() / ".flowci/exports"
    raw = path.read_bytes()
    assert b"private draft" not in raw and b"Other project" not in raw
    assert worklog.unpack(raw, "ira")[0]["id"] == note["id"]
    assert not ui._team.logs()
    form = FormData()
    form.add_field("csrf", await csrf(client, "/import", MEMBER))
    form.add_field("file", raw, filename=path.name)
    preview = await client.post("/import", headers=MEMBER, data=form)
    assert "17 мин" in await preview.text() and not ui._team.logs()
    await execute("add", "--project", name, "--minutes", "8", "--result", "Готово", "--source", "cursor")
    new = await execute("export", "--chat")
    assert new["file"] != report["file"] and new["minutes"] == 25 and path.read_bytes() == raw
    await execute("--login", "flowci", "export", "--chat", expected=1)


def test_member_migration_keeps_credentials_and_blocked_status(tmp_path):
    import sqlite3
    from flowci.workspace import Workspace, password_hash
    path = tmp_path / "previous.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE members(login TEXT PRIMARY KEY, name TEXT, password TEXT, active INTEGER DEFAULT 1, token TEXT UNIQUE)")
    db.execute("INSERT INTO members VALUES('ira','Ирина',?,1,NULL)", (password_hash("member-password"),))
    db.execute("INSERT INTO members VALUES('user','Иван',NULL,0,NULL)")
    db.commit()
    db.close()
    team = Workspace(path, "boot-password")
    assert team.authenticate("ira", "member-password")
    assert not team.members()["ira"]["admin"] and not team.members()["user"]["active"]
    team.save_member("ira", "Ирина", "", admin=True)
    team.change_password("flowci", "boot-password", "new-password", "new-password")
    team = Workspace(path, "boot-password")
    assert team.members()["ira"]["admin"] and team.members()["flowci"]["admin"]
    assert team.authenticate("flowci", "new-password")
    assert not team.authenticate("flowci", "boot-password")


async def test_delegate_admin_and_block_accounts(webapp):
    client, ui, _ = webapp
    team = ui._team
    team.save_member("ira", "Ирина", "member-password", create=True)
    owner = await csrf(client)
    user = await csrf(client, "/account", MEMBER)
    promote = dict(login="ira", name="Ирина", csrf=owner, role="admin", active="yes")
    assert (await client.post("/team", headers=ADMIN, data=promote)).status == 200
    assert "Добавить участника" in await (await client.get("/team", headers=MEMBER)).text()
    for target in ["flowci", "ira"]:
        forbidden = dict(login=target, name="Стоп", role="member", active="no", csrf=user)
        assert (await client.post("/team", headers=MEMBER, data=forbidden)).status == 403
        assert team.members()[target]["admin"] and team.members()[target]["active"]
    create = dict(login="max", name="Максим", role="admin", create="1", csrf=user, password="another-password")
    assert (await client.post("/team", headers=MEMBER, data=create)).status == 200
    assert team.members()["max"]["admin"]
    token = team.rotate_token("max")
    target = dict(login="max", name="Максим", role="member", active="no", csrf=user)
    assert (await client.post("/team", headers=MEMBER, data=target)).status == 200
    assert not team.authenticate("max", "another-password")
    assert not team.members()["max"]["admin"]
    assert (await client.post("/team", headers=MEMBER, data=target | {"active": "yes"})).status == 200
    assert team.authenticate("max", "another-password")
    assert team.token_owner(token) is None
    assert (await client.post("/team", headers=ADMIN, data=promote | {"role": "member"})).status == 200
    assert (await client.post("/team", headers=MEMBER, data=target)).status == 403
    with pytest.raises(PermissionError):
        team.save_member("max", "Максим", "", actor="ira", admin=True)


@pytest.mark.parametrize("login,auth,current", [("ira", MEMBER, "member-password"), ("flowci", ADMIN, "test-password")])
async def test_password_change_own_only(webapp, login, auth, current):
    client, ui, _ = webapp
    team = ui._team
    team.save_member("ira", "Ирина", "member-password", create=True)
    token = team.rotate_token(login)
    new = "новый-пароль-2026"
    data = dict(csrf=await csrf(client, "/account", auth), action="password", current=current, new=new,
                confirmation=new, login="flowci" if login == "ira" else "ira")
    assert (await client.post("/account", headers=auth, data=data | {"csrf": ""})).status == 403
    for changes in (dict(current="wrong"), dict(confirmation="mismatch"), dict(new="a", confirmation="a"),
                    dict(new=current, confirmation=current)):
        response = await client.post("/account", headers=auth, data=data | changes)
        assert response.status == 422 and current not in await response.text()
        assert team.token_owner(token) == login
    result = await client.post("/account", headers=auth, data=data)
    assert result.status == 200 and "Пароль изменён" in await result.text()
    assert team.token_owner(token) is None
    assert (await client.get("/account", headers=auth)).status == 401
    assert (await client.get("/account", headers=ADMIN if login == "ira" else MEMBER)).status == 200
    updated = {"Authorization": "Basic " + base64.b64encode(f"{login}:{new}".encode()).decode()}
    assert (await client.get("/account", headers=updated)).status == 200
    assert (await client.post("/account", headers=updated, data=data)).status == 403
    issue = dict(csrf=await csrf(client, "/account", updated), issue="")
    response = await client.post("/account", headers=updated, data=issue)
    assert "Скопируйте ключ" in await response.text()


def test_windows_folder_picker(monkeypatch):
    """Use real ctypes buffers even on test hosts without the Windows shell."""
    import ctypes
    from types import SimpleNamespace
    from unittest.mock import Mock

    monkeypatch.setattr(sys, "path", sys.path.copy())
    from flowci import project_setup as setup

    shell, ole = Mock(), Mock()
    monkeypatch.setattr(setup, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(setup, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(shell32=shell, ole32=ole), raising=False)
    ole.OleInitialize.return_value = 0

    def browse(pointer):
        info = pointer._obj
        info.display[0] = "Я"
        info.display[1] = "\0"
        return 123

    def get_path(item, output):
        assert item.value == 123 and output.value == "Я"
        output.value = r"C:\Рабочие проекты\Пример"
        return True

    shell.SHBrowseForFolderW.side_effect = browse
    shell.SHGetPathFromIDListW.side_effect = get_path
    assert setup.choose_folder() == r"C:\Рабочие проекты\Пример"
    assert ole.CoTaskMemFree.call_args.args[0].value == 123

    shell.SHBrowseForFolderW.side_effect = None
    shell.SHBrowseForFolderW.return_value = None
    assert setup.choose_folder() == ""
    assert ole.OleUninitialize.call_count == 2
    ole.CoTaskMemFree.assert_called_once()

    ole.OleInitialize.return_value = -1
    with pytest.raises(OSError, match="окно выбора папки"):
        setup.choose_folder()
    assert ole.OleUninitialize.call_count == 2
