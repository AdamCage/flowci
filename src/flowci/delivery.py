"""Publish accepted worklogs independently of editor and browser requests."""

import asyncio
import html
import logging
from contextlib import suppress

from flowci.vikunja import VikunjaClient
from flowci.workspace import digest


class Delivery:
    def __init__(self, team, store, settings, tasks, local, bookstack):
        self.team = team
        self.store = store
        self.mirror = local and settings.vikunja_mirror
        self.vik = VikunjaClient(settings) if self.mirror else (
            tasks if not local and settings.vikunja_publish else None)
        self.book = bookstack if settings.bookstack_publish else None
        self.signal = asyncio.Event()
        self.targets = {k for k, v in (("vikunja", self.vik), ("bookstack", self.book)) if v}
        team.targets = self.targets
        team.wake = self.signal.set

    async def lifetime(self, app):
        worker = asyncio.create_task(self.run())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            if self.mirror:
                await self.vik.aclose()

    async def run(self):
        while True:
            self.signal.clear()
            try:
                await self.drain()
            except Exception:
                logging.exception("Ошибка очереди публикаций FlowCI")
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.signal.wait(), timeout=60)

    async def drain(self):
        rows = self.team.rows("""SELECT w.*,q.target FROM deliveries q JOIN worklogs w ON q.entry=w.id
                                 ORDER BY w.day,w.rowid""")
        for r in rows:
            if r["target"] not in self.targets:
                continue
            try:
                if r["target"] == "vikunja":
                    await self.comment(r)
                else:
                    await self.publish(r)
            except Exception as exc:
                logging.warning("Повтор публикации %s через минуту (%s)", r["target"], type(exc).__name__)
                continue
            with self.team.connection(True) as db:
                db.execute("DELETE FROM deliveries WHERE entry=? AND target=?", (r["id"], r["target"]))

    async def comment(self, row):
        task = row["task"]
        if self.mirror:
            marker = f"flowci-event:local-{task}"
            remote = await self.vik.find_task_by_marker(marker)
            if not remote:
                title = self.team.rows("SELECT title FROM local_tasks WHERE id=?",task)[0]["title"]
                remote = await self.vik.create_task(title=title, description=row["project"],
                    due_date=None, labels=[], event_marker=marker)
            task = remote.id
        marker = "FlowCI-" + digest(row["id"])
        if any(marker in c.text for c in await self.vik.list_comments(task)):
            return
        text = f'{row["project"]} · {row["login"]} · {row["day"]} · {row["minutes"]} мин'
        body = html.escape(text + "\n\n" + row["result"] + "\n\n" + marker).replace("\n","<br>")
        await self.vik.add_comment(task, body)

    async def publish(self, row):
        # A late offline import may add history but cannot undo newer documentation.
        latest = next(r for r in self.team.logs(project=row["project"])
                      if r["topic"].casefold() == row["topic"].casefold())
        if latest["id"] != row["id"]:
            return
        title = row["project"] + " · " + row["topic"]
        key = "page:" + digest(title.casefold())
        saved = self.store.get_meta(key)
        page_id, _, previous = (saved or "").partition("/")
        current = await self.book.publish(title, row["documentation"], int(page_id or 0), previous)
        self.store.set_meta(key, f'{current.id}/{digest(current.text)}')
