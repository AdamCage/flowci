from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from flowci.bookstack import BookStack, BookStackError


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
async def test_publication_preserves_manual_changes_and_recovers_post():
    import json
    from flowci.workspace import digest
    pages = []
    writes = []

    def respond(request):
        if request.method == "GET":
            if request.url.path.endswith("/pages"):
                return httpx.Response(200, json={"data":pages})
            return httpx.Response(200,json=pages[0])
        writes.append(request.method)
        payload = json.loads(request.content)
        if request.method == "POST":
            pages.append(dict(payload,id=88,draft=False))
        else:
            pages[0].update(payload)
        return httpx.Response(200,json=pages[0])

    client = httpx.AsyncClient
    with patch("flowci.bookstack.httpx.AsyncClient", side_effect=lambda **kw: client(
            **kw, transport=httpx.MockTransport(respond))):
        book = BookStack("http://bookstack.example",7,"token","secret")
    try:
        page = await book.publish("FlowCI · API","Rev 1",0,"")
        assert await book.publish("FlowCI · API","Rev 1",0,"") == page
        await book.publish("FlowCI · API","Rev 2",page.id,digest(page.text))
        assert writes == ["POST","PUT"]
        pages[0]["markdown"] = "Manual"
        with pytest.raises(BookStackError):
            await book.publish("FlowCI · API","Rev 3",page.id,digest("Rev 2"))
        assert pages[0]["markdown"] == "Manual"
    finally:
        await book.aclose()
