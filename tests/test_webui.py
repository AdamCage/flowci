from __future__ import annotations

import base64
import re
from dataclasses import replace
from hashlib import sha256
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from flowci.bookstack import BookStack, BookStackPage
from flowci.config import load_settings
from flowci.formatting import STATUS_DOING, STATUS_DONE, STATUS_TODO
from flowci.ingest import create_app
from flowci.store import Store
from flowci.vikunja import Task, VikunjaClient
from flowci.webui import FlowCIWeb

_AUTH = {"Authorization": "Basic " + base64.b64encode(b"flowci:local-test-password").decode()}


@pytest.fixture
async def workspace(tmp_path):
    settings = replace(load_settings(), flowci_web_password="local-test-password", tg_bot_token="", flowci_timezone="Europe/Moscow")
    store = Store(tmp_path / "flowci.db")
    vikunja = AsyncMock(spec=VikunjaClient)
    bookstack = AsyncMock(spec=BookStack)
    webui = FlowCIWeb(settings, vikunja, store, bookstack)
    async with TestClient(TestServer(create_app(AsyncMock(), "ingest-token", configure_ui=webui.register))) as client:
        yield client, vikunja, bookstack
    store.close()


def _form_value(html: str, name: str) -> str:
    field = re.search(rf'name="{name}" value="([^"]*)"', html)
    assert field is not None
    return field.group(1)


@pytest.mark.asyncio
async def test_browser_assets_follow_deployed_content(workspace) -> None:
    client, _, _ = workspace
    login = await (await client.get("/login")).text()
    tasks = await (await client.get("/tasks", headers=_AUTH)).text()
    for extension in ("css", "js"):
        path = f"/assets/flowci.{extension}"
        content = await (await client.get(path)).read()
        url = f"{path}?v={sha256(content).hexdigest()[:16]}"
        assert url in tasks
        assert await (await client.get(url)).read() == content
        if extension == "css":
            assert url in login and b".signin-main" in content


@pytest.mark.asyncio
async def test_web_access_and_scoped_knowledge(workspace) -> None:
    client, vikunja, bookstack = workspace
    page = BookStackPage(77, "Настройка <пилота>", "https://book.example/link/77", "Начните с <script>.")
    bookstack.search.return_value = [page]
    bookstack.read_page.side_effect = lambda page_id: page if page_id == 77 else None
    async with client.get("/knowledge?q=test") as response:
        assert response.status == 401
        assert response.headers["WWW-Authenticate"].startswith("Basic ")
    async with client.get("/tasks", headers={**_AUTH, "Host": "other.example"}) as response:
        assert response.status == 403
    bookstack.search.assert_not_awaited()
    vikunja.list_tasks.assert_not_awaited()
    assert (await client.get("/health")).status == 200
    assert (await client.post("/v1/events", headers=_AUTH, json={})).status == 401
    async with client.get("/knowledge", params={"q": "начало & настройка"}, headers=_AUTH) as response:
        html = await response.text()
        assert "Настройка &lt;пилота&gt;" in html
        assert "/knowledge/77?q=" in html
    bookstack.search.assert_awaited_once_with("начало & настройка")
    async with client.get("/knowledge/77?q=test", headers=_AUTH) as response:
        assert response.headers["Cache-Control"] == "no-store"
        assert "Начните с &lt;script&gt;." in await response.text()
    assert (await client.get("/knowledge/78", headers=_AUTH)).status == 404


@pytest.mark.asyncio
async def test_create_task_is_repeat_safe_and_requires_form_token(workspace) -> None:
    client, vikunja, _ = workspace

    async def create(**kwargs):
        task = Task(11, kwargs["title"], due_date=kwargs["due_date"], labels=kwargs["labels"])
        kwargs["on_created"](task)
        return task

    vikunja.create_task.side_effect = create
    html = await (await client.get("/tasks/new", headers=_AUTH)).text()
    fields = {"key": _form_value(html, "key"), "title": "Новая задача", "due": "2026-12-01T10:00"}
    assert (await client.post("/tasks/new", headers=_AUTH, data=fields)).status == 403
    vikunja.create_task.assert_not_awaited()
    fields["csrf"] = _form_value(html, "csrf")
    response = await client.post("/tasks/new", headers=_AUTH, data=fields, allow_redirects=False)
    assert response.status == 303 and response.headers["Location"] == "/tasks/11?notice=created"
    response = await client.post("/tasks/new", headers=_AUTH, data=fields, allow_redirects=False)
    assert response.status == 303 and response.headers["Location"] == "/tasks/11"
    vikunja.create_task.assert_awaited_once()
    assert vikunja.create_task.await_args.kwargs["due_date"] == "2026-12-01T07:00:00+00:00"


@pytest.mark.asyncio
async def test_edit_requires_current_card_and_explicit_completion(workspace) -> None:
    client, vikunja, _ = workspace
    task = Task(17, "Сверить отчёт", labels=[STATUS_TODO])
    vikunja.get_project_task.return_value = task
    vikunja.update_task.return_value = replace(task, labels=[STATUS_DONE], done=True)
    html = await (await client.get("/tasks/17", headers=_AUTH)).text()
    fields = {
        "csrf": _form_value(html, "csrf"), "revision": _form_value(html, "revision"),
        "title": task.title, "status": STATUS_DONE, "intent": "save",
    }
    assert (await client.post("/tasks/17", headers=_AUTH, data=fields)).status == 422
    assert (await client.post("/tasks/17", headers=_AUTH, data={**fields, "revision": "old"})).status == 409
    assert (await client.get("/tasks/999999999999999", headers=_AUTH)).status == 404
    vikunja.update_task.assert_not_awaited()
    response = await client.post("/tasks/17", headers=_AUTH, data={**fields, "intent": "complete", "status": STATUS_DOING},
                                 allow_redirects=False)
    assert response.status == 303
    assert vikunja.update_task.await_args.kwargs["done"] is True
    assert vikunja.update_task.await_args.kwargs["expected_task"] == task
