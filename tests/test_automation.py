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
    assert controls[0][-1] == "new"
    assert not local._team.logs() and "Client" not in local._team.projects()
    assert not await local._tasks_store.list_tasks()
    results = await asyncio.gather(*(local._batch(raw,"flowci") for _ in range(2)))
    assert sorted(r[1] for r in results) == [0,2]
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
            repo = home / name
            repo.mkdir()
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
