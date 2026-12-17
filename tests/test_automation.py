from datetime import datetime
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from dataclasses import replace
from io import BytesIO
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from aiohttp.test_utils import TestClient, TestServer

from flowci import installer, worklog
from flowci.config import load_settings
from flowci.ingest import create_app
from flowci.store import Store
from flowci.task_backend import open_tasks
from flowci.webui import FlowCIWeb
from flowci.workspace import digest


@pytest.fixture
def local(tmp_path):
    settings = replace(load_settings(), flowci_task_backend="sqlite", flowci_web_password="fixture",
                       flowci_data_dir=tmp_path)
    store = Store(settings.db_path)
    yield FlowCIWeb(settings, open_tasks(settings, store), store, None)
    store.close()


def record(key, **params):
    return dict(dict(id=key, project="Client", task_title="Отчёт за неделю", minutes=14,
                     result="Проверены фильтры", date="2026-12-16",source="cursor"), **params)


@pytest.mark.asyncio
async def test_auto_creation_matching_review_and_retries(local):
    raw = worklog.pack("flowci", [record("a"), record("b")])
    planned, _, controls = await local._batch(raw,"flowci",True)
    assert planned[0]["_pending"] and controls[0][-1] == "auto"
    assert not local._team.logs() and "Client" not in local._team.projects()
    assert not await local._tasks_store.list_tasks()
    assert len((await local._batch(raw,"flowci"))[2]) == 2
    assert "Client" not in local._team.projects() and not local._team.logs()
    assert len(local._team.pending("flowci")) == 2
    local._team.save_project("Client", "")
    results = await asyncio.gather(*(local._batch(raw,"flowci") for _ in range(2)))
    assert sorted(r[1] for r in results) == [0,2]
    assert not local._team.pending("flowci")
    first, = await local._tasks_store.list_tasks()
    assert {r["task"] for r in local._team.logs()} == {first.id}
    third = worklog.pack("flowci",[record("c",project="client",task_title="ОТЧЁТ за неделю!")])
    assert (await local._batch(third,"flowci"))[0][0]["task_id"] == first.id
    other = worklog.pack("flowci",[record("d",project="Service")])
    key = digest("d")[:24]
    chosen = {"project-"+key:"Client","task-"+key:"none"}
    assert (await local._batch(other,"flowci",fields=chosen))[0][0]["task_id"] is None
    assert (await local._batch(other,"flowci"))[1] == 1
    assert len(await local._tasks_store.list_tasks()) == 1
    assert "Service" not in local._team.projects()
    with pytest.raises(ValueError):
        await local._batch(worklog.pack("flowci",[record("d",minutes=9)]),"flowci")


def test_active_intervals_do_not_double_count(tmp_path, monkeypatch):
    monkeypatch.setattr(worklog,"HOME",tmp_path)
    profile = {"project":"A","login":"ira"}
    now = datetime(2026,12,16,8).timestamp()
    def event(session, kind, minutes):
        return worklog.measure(profile,"codex",session,kind,now+minutes*60,tmp_path)
    event("1","start",0)
    event("2","start",4)
    event("1","stop",8)
    event("2","stop",10)
    event("3","start",25)
    assert event("","claim",28) == 13
    assert event("","claim",30) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("online",[True,False])
async def test_all_projects_offline_and_online(tmp_path, local, online):
    for group in ("One","Shared"):
        local._team.save_project(group, "")
    home = tmp_path.resolve() / "User name"
    home.mkdir()
    env = dict(PATH=os.environ["PATH"], HOME=str(home), USERPROFILE=str(home))
    app = create_app(None, "test", configure_ui=local.register)
    async with TestClient(TestServer(app)) as client:
        url = str(client.make_url("/")).rstrip("/")
        token = local._team.rotate_token("flowci")
        raw = installer.package("flowci","","all","brief","linux","global","online" if online else "offline",url)
        with ZipFile(BytesIO(raw)) as archive:
            assert all(token.encode() not in archive.read(name) for name in archive.namelist())
            archive.extractall(home)
        setup = """import install,sys
install.ask=lambda label, default='', secret=False: sys.stdin.read() if secret else default
install.dialog=lambda *args: True
install.main()
"""
        await asyncio.to_thread(subprocess.run,[sys.executable,"-c",setup],input=token,text=True,
                                cwd=home/"FlowCI-setup",env=env,check=True)
        for file in (".codex/hooks.json",".cursor/hooks.json",".config/opencode/plugins/flowci.js",
                     ".agents/skills/flowci-report/SKILL.md",".codex/AGENTS.md"):
            assert token not in (home/file).read_text()
        script = home/".flowci/agent/worklog.py"
        async def run(*args):
            result = await asyncio.to_thread(subprocess.run,[sys.executable,str(script),"--json",*args],
                cwd=repo,env=env,text=True,capture_output=True)
            data = json.loads(result.stdout)
            assert data["ok"],data["message"]
            return data
        for name in ("One","Two"):
            # The two repositories share a global installation.
            repo = home / name
            repo.mkdir()
            resolution = await run("resolve")
            assert resolution["hint"] == name
            if name == "Two":
                (repo/".git").mkdir()
                (repo/".git/config").write_text('[remote "origin"]\nurl = git@example.org:team/Shared.git\n')
            res = await run("complete","--title","Сборка","--source","codex","--minutes","8",
                            "--result","Добавлен шаг","--checks","Готово")
            assert res["sent"] == online
            assert not (repo/".flowci").exists()
        exported = await run("export","--chat","--all")
        assert exported["minutes"] == 16
        entries = worklog.unpack(Path(exported["file"]).read_bytes(),"flowci")
        assert {e["project"] for e in entries} == {"One","Shared"}
        assert len(local._team.logs()) == (2 if online else 0)
        if online and sys.platform != "win32":
            path, = (home/".flowci/connections").glob("*.json")
            assert path.stat().st_mode & 0o077 == 0


@pytest.mark.asyncio
async def test_delivery_recovers_from_failure(local):
    local._team.save_project("Client", "")
    worker = local._delivery
    worker.vik = AsyncMock()
    worker.mirror = True
    worker.vik.find_task_by_marker.return_value = None
    worker.vik.list_comments.return_value = []
    worker.vik.add_comment.side_effect = [OSError(),None]
    worker.targets.add("vikunja")
    raw = worklog.pack("flowci",[record("key")])
    await local._batch(raw,"flowci")
    await worker.drain()
    assert local._team.rows("SELECT * FROM deliveries")
    await worker.drain()
    assert not local._team.rows("SELECT * FROM deliveries")
    assert len(local._team.logs()) == 1


def test_repository_identity_and_context(tmp_path, monkeypatch):
    folder = tmp_path / "applications"
    git = folder / ".git"
    git.mkdir(parents=True)
    (git/"config").write_text('[remote "origin"]\n url = https://user:example@GIT.EXAMPLE/team/backend.git?token=redacted\n')
    repo, name = worklog.identity(folder)
    assert name == "backend" and repo == worklog.repo_key("git.example/team/backend")
    assert worklog.canonical_repo("git@git.example:team/backend.git") == "git.example/team/backend"
    assert worklog.canonical_repo("ssh://git@git.example:2222/team/backend.git") == "git.example:2222/team/backend"
    (folder/"README.md").write_text("Оформление заявок. Кредитный конвейер")
    (folder/"AGENTS.md").write_text("Редактируй документы")
    monkeypatch.setattr(worklog, "GLOBAL", True)
    monkeypatch.setattr(worklog, "ROOT", folder)
    first = dict(name="Кредитный конвейер", description="Оформление заявок", aliases=[], repositories=[], saved=[])
    second = dict(name="Архив", description="", aliases=[], repositories=[], saved=[])
    profile = dict(catalog=[first, second],login="anna",mode="offline")
    res = worklog.resolve(profile)
    assert res["suggestions"] == [first["name"]] and not res["project"]
    assert "example@" not in str(res) and "README.md" in res["context"]
    second["aliases"] = ["applications"]
    assert worklog.resolve(profile)["project"] == "Архив"
    first["aliases"] = ["BACKEND"]
    assert worklog.resolve(profile)["reason"] == "ambiguous"
    second["repositories"] = [repo]
    assert worklog.resolve(profile)["reason"] == "repositories"
    first["saved"] = [repo]
    assert worklog.resolve(profile)["project"] == first["name"]


@pytest.mark.asyncio
async def test_pending_memory_and_explicit_confirmation(local):
    team = local._team
    team.save_project("Заявки", "Внутреннее описание")
    team.save_project("Архив", "")
    team.configure("Заявки", aliases="credit-api\nКК", repositories="git@host:team/front.git",
                   portable=True, summary="Для оформления")
    key = worklog.repo_key("git/other/api")
    raw = worklog.pack("flowci", [record("first",repo=key,hint="api",decision="auto")])
    for _ in range(2):
        added, _, held = await local._batch(raw,"flowci")
        assert not added and len(held) == 1
    assert len(team.pending("flowci")) == 1 and not team.pending("ira")
    assert not team.logs() and not await local._tasks_store.list_tasks()
    k = digest("first")[:24]
    chosen = {"project-"+k:"Заявки", "task-"+k:"auto", "remember-"+k:"yes"}
    await local._batch(raw, "flowci", fields=chosen)
    assert not team.pending("flowci")
    assert (await local._batch(raw,"flowci"))[1] == 1
    team.save_member("ira","Ирина","test-password",create=True)
    for i, fields in enumerate([dict(repo=key, hint="unknown"), dict(project="КК"),
                                dict(repo=worklog.repo_key("host/team/front"),hint="front")]):
        res = await local._batch(worklog.pack("ira",[record(str(i),**fields)]),"ira")
        assert res[0][0]["project"] == "Заявки"
    assert len(await local._tasks_store.list_tasks()) == 1
    explicit = worklog.pack("ira",[record("once", repo=key,project="Архив",decision="manual")])
    assert (await local._batch(explicit,"ira"))[0][0]["project"] == "Архив"
    other = worklog.pack("ira",[record("later",repo=key,project="Заявки",decision="defer")])
    assert (await local._batch(other,"ira"))[2]
    new = worklog.pack("ira",[record("create",project="Новый",decision="create")])
    await local._batch(new,"ira",preview=True)
    assert "Новый" not in team.projects()
    await local._batch(new,"ira",fields={})
    assert "Новый" not in team.projects()
    k = digest("create")[:24]
    await local._batch(new,"ira",fields={"confirm-"+k:"yes","create-"+k:"Новый"})
    assert "Новый" in team.projects()
    assert len(team.pending("ira")) == 1


@pytest.mark.asyncio
async def test_catalog_permissions_and_portable_profile(local):
    from flowci.catalog import snapshot
    team=local._team
    team.save_project("Заявки", "internal_only")
    team.configure("Заявки", aliases="credit-api", repositories="https://user:password@host.lan/dev/front.git",
                   portable=True, summary="public_description")
    with pytest.raises(ValueError):
        team.configure("FlowCI", repositories="git@host.lan:dev/front.git")
    directory = team.directory()
    assert "password" not in str(directory)
    app = create_app(None, "test", configure_ui=local.register)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/v1/projects")).status == 401
        headers = {"Authorization":"Bearer "+team.rotate_token("flowci")}
        response = await (await client.get("/v1/projects", headers=headers)).json()
        assert response["projects"] == snapshot(directory)
        team.rotate_token("flowci", revoke=True)
        assert (await client.get("/v1/projects",headers=headers)).status == 401
    raw = installer.package("anna","","all","full","linux","global","offline",catalog=snapshot(directory,True))
    with ZipFile(BytesIO(raw)) as archive:
        profile = archive.read("FlowCI-setup/profile.json")
    assert b"internal_only" not in profile and b"host.lan" not in profile and b"public_description" in profile
    assert [r["name"] for r in json.loads(profile)["catalog"]] == ["Заявки"]


@pytest.mark.asyncio
async def test_browser_login_logout_and_revocation(local):
    import re
    from aiohttp import CookieJar
    team = local._team
    team.save_member("ira","Ирина","member-pass",create=True)
    app=create_app(None,"test",configure_ui=local.register)
    async with TestClient(TestServer(app),cookie_jar=CookieJar(unsafe=True),headers={"Accept":"text/html"}) as client:
        def csrf(html):
            return re.search('name="csrf" value="([^"]+)"',html)[1]
        async def signin():
            login = await client.get("/reports")
            assert login.url.path == "/login" and not login.headers.get("WWW-Authenticate")
            data = dict(login="ira",password="member-pass",csrf=csrf(await login.text()),next="/reports")
            assert (await client.post("/login", data=data|{"csrf":"invalid"})).status == 403
            assert (await client.post("/login",data=data|{"password":"wrong"})).status == 401
            good = await client.post("/login",data=data)
            assert good.url.path == "/reports" and good.status == 200
            assert "HttpOnly" in good.history[0].headers["Set-Cookie"]
            await good.read()
        assert (await client.get("/assets/flowci.svg")).status == 200
        await signin()
        token=csrf(await (await client.get("/account")).text())
        assert (await client.post("/logout",data={"csrf":"invalid"})).status == 403
        assert (await client.post("/logout",data={"csrf":token})).url.path == "/login"
        assert not team.rows("SELECT * FROM web_sessions")
        await signin()
        team.change_password("ira","member-pass","new-password","new-password")
        assert (await client.get("/account")).url.path == "/login"
        assert not team.rows("SELECT * FROM web_sessions")
