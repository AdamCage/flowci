from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from aiogram import Bot
from aiogram.types import Update

from flowci.bookstack import BookStack, BookStackError, BookStackPage
from flowci.config import load_settings
from flowci.store import Store
from flowci.telegram import build_dispatcher


@pytest.mark.asyncio
async def test_bookstack_uses_book_scope_and_reads_unrendered_page() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Token example-id:example-secret"
        assert request.method == "GET"
        if request.url.path == "/wiki/api/search/book/7":
            assert request.url.params["query"] == "{type:page} настройка"
            return httpx.Response(200, json={"data": [
                {"id": 80, "name": "Настройка", "book_id": 7, "type": "page", "draft": False},
                {"id": 81, "name": "Другая книга", "book_id": 8, "type": "page", "draft": False},
                {"id": 82, "name": "Черновик", "book_id": 7, "type": "page", "draft": True},
            ]})
        if request.url.path == "/wiki/api/pages/82":
            return httpx.Response(403, json={"secret": "vendor error payload"})
        if request.url.path == "/wiki/api/pages/83":
            return httpx.Response(503, json={"secret": "vendor error payload"})
        page_id = int(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={
            "id": page_id, "name": "Настройка", "draft": False, "book_id": 7 if page_id == 80 else 8,
            "raw_html": "<h2>Порядок</h2><p>Первый шаг</p><script>hidden</script>",
            "html": "<p>Rendered content from an included page</p>",
        })

    http_client = httpx.AsyncClient
    with patch("flowci.bookstack.httpx.AsyncClient", side_effect=lambda **kwargs: http_client(
        **kwargs, transport=httpx.MockTransport(respond)
    )):
        bookstack = BookStack("https://docs.example.org/wiki/", 7, "example-id", "example-secret")
    try:
        pages = await bookstack.search("настройка")
        assert [(page.id, page.url) for page in pages] == [(80, "https://docs.example.org/wiki/link/80")]
        page = await bookstack.read_page(80)
        assert page is not None and page.text == "Порядок\nПервый шаг"
        assert await bookstack.read_page(81) is None
        assert await bookstack.read_page(82) is None
        with pytest.raises(BookStackError) as error:
            await bookstack.read_page(83)
        assert "vendor error payload" not in str(error.value)
    finally:
        await bookstack.aclose()


@pytest.mark.asyncio
async def test_kb_command_only_reaches_bookstack_from_bound_private_chat(tmp_path) -> None:
    store = Store(tmp_path / "flowci.db")
    store.bind_owner_chat(42, 42)
    bookstack = AsyncMock(spec=BookStack)
    bookstack.search.return_value = []
    bookstack.read_page.return_value = BookStackPage(80, "Настройка", "https://docs.example.org/link/80", "Первый шаг")
    settings = replace(load_settings(), tg_allowed_user_ids=(42,))
    bot = Bot(token="123:testing")
    task_agent = AsyncMock()
    dispatcher = build_dispatcher(settings, store, task_agent, bookstack=bookstack)

    def message(user_id: int, chat_type: str, chat_id: int, text: str = "/kb настройка") -> Update:
        return Update.model_validate({"update_id": 1, "message": {
            "message_id": 1, "date": 1, "text": text,
            "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
            "chat": {"id": chat_id, "type": chat_type},
        }})

    try:
        with patch.object(bot.session, "make_request", new_callable=AsyncMock) as send:
            await dispatcher.feed_update(bot, message(99, "private", 99))
            await dispatcher.feed_update(bot, message(42, "group", -42))
            bookstack.search.assert_not_awaited()
            send.assert_not_awaited()
            await dispatcher.feed_update(bot, message(42, "private", 42))
            bookstack.search.assert_awaited_once_with("настройка")
            send.assert_awaited_once()
            response = send.await_args.args[1]
            assert response.text == "В настроенной книге ничего не найдено."
            assert response.link_preview_options.is_disabled
            await dispatcher.feed_update(bot, message(42, "private", 42, "/kb_page 80"))
            bookstack.read_page.assert_awaited_once_with(80)
            response = send.await_args.args[1]
            assert response.text == "Настройка\nhttps://docs.example.org/link/80\n\nПервый шаг"
            task_agent.handle.assert_not_awaited()
    finally:
        await bot.session.close()
        store.close()
