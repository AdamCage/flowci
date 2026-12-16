"""Read and publish within to one configured BookStack book."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser

import httpx

from flowci.config import Settings


class BookStackError(RuntimeError):
    pass


@dataclass(frozen=True)
class BookStackPage:
    id: int
    title: str
    url: str
    text: str = ""


class BookStack:
    def __init__(self, base_url: str, book_id: int, token_id: str, token_secret: str) -> None:
        try:
            url = httpx.URL(base_url)
        except httpx.InvalidURL:
            raise ValueError("Укажите HTTP(S)-адрес BookStack в BOOKSTACK_URL.") from None
        if url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError("Укажите HTTP(S)-адрес BookStack без учётных данных, запроса и фрагмента.")
        if any(not value or any(not 33 <= ord(char) <= 126 or char == ":" for char in value)
               for value in (token_id, token_secret)):
            raise ValueError("Проверьте BOOKSTACK_TOKEN_ID и BOOKSTACK_TOKEN_SECRET.")
        self._url = str(url).rstrip("/")
        self._book_id = book_id
        self._client = httpx.AsyncClient(
            base_url=f"{self._url}/api/",
            headers={"Authorization": f"Token {token_id}:{token_secret}", "Accept": "application/json"},
            timeout=httpx.Timeout(10.0),
            follow_redirects=False, trust_env=False,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> BookStack | None:
        values = (settings.bookstack_url, settings.bookstack_token_id, settings.bookstack_token_secret)
        if not any(values) and not settings.bookstack_book_id:
            return None
        if not all(values) or settings.bookstack_book_id < 1:
            raise ValueError(
                "Для подключения BookStack заполните BOOKSTACK_URL, BOOKSTACK_TOKEN_ID, "
                "BOOKSTACK_TOKEN_SECRET и BOOKSTACK_BOOK_ID."
            )
        return cls(
            settings.bookstack_url, settings.bookstack_book_id,
            settings.bookstack_token_id, settings.bookstack_token_secret,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(self, query: str) -> list[BookStackPage]:
        response = await self._get(f"search/book/{self._book_id}", params={
            "query": f"{{type:page}} {query}", "count": 5,
        })
        data = response.get("data") if response is not None else None
        if not isinstance(data, list):
            raise BookStackError("Не удалось выполнить поиск в настроенной книге BookStack.")
        pages = []
        for item in data:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            page = self._page(item)
            if page is not None:
                pages.append(page)
        return pages[:5]

    async def publish(self, title, markdown, page_id, previous):
        from flowci.workspace import digest
        if not page_id:
            # Recover a committed POST after a timeout, without taking over human pages.
            items = await self._get("pages", params={"filter[book_id]": self._book_id, "filter[name]":title})
            if items is None:
                raise BookStackError("Нет доступа к страницам книги.")
            match = next((p for p in items["data"] if p["name"] == title and p["book_id"] == self._book_id), None)
            if match:
                page_id = match["id"]
        payload = {"name":title, "markdown":markdown}
        if page_id:
            page = await self.read_page(page_id)
            if not page or page.title.casefold() != " ".join(title.split()).casefold():
                raise BookStackError("Страница перемещена или переименована.")
            if page.text == markdown:
                return page
            if digest(page.text) != previous:
                raise BookStackError("Страница изменена вручную.")
            response = await self._client.put(f"pages/{page_id}", json=payload)
        else:
            response = await self._client.post("pages", json=dict(payload,book_id=self._book_id))
        response.raise_for_status()
        page = await self.read_page(response.json()["id"])
        if not page:
            raise BookStackError("Не удалось проверить сохранённую страницу.")
        return page

    async def read_page(self, page_id: int) -> BookStackPage | None:
        data = await self._get(f"pages/{page_id}")
        if data is None or data.get("id") != page_id:
            return None
        return self._page(data, include_text=True)

    def _page(self, data: dict, *, include_text: bool = False) -> BookStackPage | None:
        page_id = data.get("id")
        title = data.get("name")
        if (
            type(page_id) is not int or page_id < 1 or not isinstance(title, str)
            or data.get("book_id") != self._book_id or data.get("draft") is not False
        ):
            return None
        text = ""
        if include_text:
            # Rendered HTML can include text fetched from other pages.
            markdown = data.get("markdown")
            raw_html = data.get("raw_html")
            if isinstance(markdown, str) and markdown.strip():
                text = markdown.strip()
            elif isinstance(raw_html, str):
                parser = _PageText()
                parser.feed(raw_html)
                parser.close()
                lines = "".join(parser.parts).splitlines()
                text = "\n".join(" ".join(line.split()) for line in lines if line.strip())
        return BookStackPage(page_id, " ".join(title.split()), f"{self._url}/link/{page_id}", text)

    async def _get(self, path: str, *, params: dict | None = None) -> dict | None:
        try:
            response = await self._client.get(path, params=params)
            if response.status_code in {403, 404}:
                return None
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise BookStackError("BookStack недоступен или вернул ошибку. Попробуйте позже.") from None
        if not isinstance(payload, dict):
            raise BookStackError("BookStack вернул неожиданный ответ.")
        return payload


class _PageText(HTMLParser):
    _BLOCKS = {"br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "pre", "tr"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._hidden = True
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._hidden = False
        elif tag in self._BLOCKS:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)
