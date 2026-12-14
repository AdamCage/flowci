"""Локальное хранилище задач и выбор адаптера для службы и CLI."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from flowci.config import Settings
from flowci.formatting import apply_header, with_group
from flowci.store import Store
from flowci.tasks import Comment, Task, TaskError, marker_matches
from flowci.vikunja import VikunjaClient
from flowci.workspace import DEFAULT, Workspace

_SELECT = """
    SELECT t.*, a.owner, COALESCE(s.id, 1) AS project_id
    FROM local_tasks t LEFT JOIN task_team a ON t.id=a.task
    LEFT JOIN systems s ON s.name=a.project
"""


def _task(row: sqlite3.Row) -> Task:
    return Task(
        row["id"], row["title"], row["description"], row["due_date"],
        json.loads(row["labels"]), row["priority"], bool(row["done"]),
        [row["owner"]] if row["owner"] else [], row["project_id"],
    )


def _get(db: sqlite3.Connection, task_id: int) -> Task:
    row = db.execute(_SELECT + " WHERE t.id=?", (task_id,)).fetchone()
    if row is None:
        raise TaskError(404, "Задача не найдена. Обновите список задач.")
    return _task(row)


class SQLiteTasks:
    def __init__(self, team: Workspace):
        self.team = team
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS local_tasks(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT NOT NULL,
                    due_date TEXT, labels TEXT NOT NULL, priority INTEGER NOT NULL, done INTEGER NOT NULL,
                    event_marker TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS local_comments(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL
                    REFERENCES local_tasks(id) ON DELETE CASCADE, text TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS local_comments_task ON local_comments(task_id);
                CREATE TABLE IF NOT EXISTS local_user_ids(
                    id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE REFERENCES members(login));
            """)

    @contextmanager
    def _connection(self, write=False):
        try:
            with self.team.connection(write) as db:
                yield db
        except sqlite3.Error as exc:
            raise TaskError(503, "Не удалось открыть или изменить базу задач FlowCI.") from exc

    async def aclose(self) -> None:
        # Connections only live for a single transaction.
        pass

    async def list_tasks(self) -> list[Task]:
        with self._connection() as db:
            return [_task(row) for row in db.execute(_SELECT + " ORDER BY t.id")]

    async def get_project_task(self, task_id: int) -> Task | None:
        with self._connection() as db:
            row = db.execute(_SELECT + " WHERE t.id=?", (task_id,)).fetchone()
            return _task(row) if row else None

    async def find_task_by_marker(self, marker: str) -> Task | None:
        with self._connection() as db:
            row = db.execute(_SELECT + " WHERE t.event_marker=?", (marker,)).fetchone()
            return _task(row) if row else None

    async def create_task(
        self, *, title: str, description: str, due_date: str | None, labels: list[str],
        priority: int = 0, done: bool = False, on_created=None, event_marker: str | None = None,
        binding=None,
    ) -> Task:
        if event_marker and not marker_matches(description, event_marker):
            description = (description.rstrip() + "\n" + event_marker).strip()
        with self._connection(True) as db:
            existing = db.execute("SELECT id FROM local_tasks WHERE event_marker=?", (event_marker or None,)).fetchone()
            if existing:
                task = _get(db, existing[0])
            else:
                cursor = db.execute("""INSERT INTO local_tasks
                    (title,description,due_date,labels,priority,done,event_marker) VALUES(?,?,?,?,?,?,?)""",
                    (title, description, due_date, json.dumps(labels, ensure_ascii=False), priority, done, event_marker or None))
                if binding:
                    self._bind(db, cursor.lastrowid, binding)
                task = _get(db, cursor.lastrowid)
        # Journal callbacks use a separate Store connection and must run after commit.
        if on_created:
            result = on_created(task)
            if result is not None:
                await result
        return task

    def _bind(self, db, task_id, binding):
        project, owner, parent = binding
        if parent:
            _get(db, parent)
        self.team.assign_in(db, task_id, project, owner, parent)

    async def update_task(
        self, task_id: int, *, title: str | None = None, description: str | None = None,
        done: bool | None = None, priority: int | None = None, due_date: str | None = None,
        set_due_date: bool = False, header: dict | None = None, body: str | None = None,
        body_append: str | None = None, label_group: tuple[str, ...] | None = None,
        label_value: str | None = None, expected_task: Task | None = None, binding=None,
    ) -> Task:
        with self._connection(True) as db:
            current = _get(db, task_id)
            if expected_task is not None and current != expected_task:
                raise TaskError(409, "Задача изменилась. Откройте карточку заново.")
            if description is None:
                description = current.description
                if header or body is not None or body_append:
                    description = apply_header(description, header or {}, body=body, body_append=body_append)
            labels = current.labels if label_group is None else with_group(current.labels, label_group, label_value)
            db.execute("""UPDATE local_tasks SET title=?,description=?,due_date=?,labels=?,priority=?,done=?
                          WHERE id=?""", (
                current.title if title is None else title, description,
                due_date if set_due_date else current.due_date, json.dumps(labels, ensure_ascii=False),
                current.priority if priority is None else priority, current.done if done is None else done, task_id))
            if binding:
                self._bind(db, task_id, binding)
            return _get(db, task_id)

    async def sync_task_labels(self, task_id: int, labels: list[str]) -> None:
        with self._connection(True) as db:
            _get(db, task_id)
            db.execute("UPDATE local_tasks SET labels=? WHERE id=?", (json.dumps(labels, ensure_ascii=False), task_id))

    async def delete_task(self, task_id: int) -> None:
        with self._connection(True) as db:
            _get(db, task_id)
            db.execute("UPDATE task_team SET parent=NULL WHERE parent=?", (task_id,))
            db.execute("DELETE FROM task_team WHERE task=?", (task_id,))
            db.execute("DELETE FROM local_tasks WHERE id=?", (task_id,))

    async def add_comment(self, task_id: int, text: str) -> Comment:
        created = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connection(True) as db:
            _get(db, task_id)
            cursor = db.execute("INSERT INTO local_comments(task_id,text,created) VALUES(?,?,?)",
                                (task_id, text, created))
            return Comment(cursor.lastrowid, task_id, text, created)

    async def list_comments(self, task_id: int) -> list[Comment]:
        with self._connection() as db:
            _get(db, task_id)
            return [Comment(**dict(row)) for row in db.execute(
                "SELECT * FROM local_comments WHERE task_id=? ORDER BY id", (task_id,))]

    async def find_user(self, query: str) -> int | None:
        key = query.strip().casefold()
        with self._connection(True) as db:
            members = db.execute("SELECT login,name FROM members WHERE active=1").fetchall()
            matches = [r["login"] for r in members if r["login"] == key]
            if not matches:
                matches = [r["login"] for r in members if r["name"].casefold() == key]
            if len(matches) != 1:
                return None
            db.execute("INSERT OR IGNORE INTO local_user_ids(login) VALUES(?)", matches)
            return db.execute("SELECT id FROM local_user_ids WHERE login=?", matches).fetchone()[0]

    async def current_user(self) -> tuple[int, str]:
        owner = await self.find_user("flowci")
        if owner is None:
            raise TaskError(404, "Учётная запись оператора недоступна.")
        return owner, "flowci"

    async def assign_me(self, task_id: int) -> None:
        owner, _ = await self.current_user()
        await self.assign_user(task_id, owner)

    async def assign_user(self, task_id: int, user_id: int) -> None:
        with self._connection(True) as db:
            _get(db, task_id)
            row = db.execute("""SELECT m.login FROM members m JOIN local_user_ids u ON u.login=m.login
                                WHERE m.active=1 AND u.id=?""", (user_id,)).fetchone()
            if not row:
                raise TaskError(404, "Сотрудник недоступен. Выберите активного участника.")
            db.execute("""INSERT INTO task_team(task,project,owner) VALUES(?,?,?)
                          ON CONFLICT(task) DO UPDATE SET owner=excluded.owner""", (task_id, DEFAULT, row[0]))


TaskBackend = SQLiteTasks | VikunjaClient


def open_tasks(settings: Settings, store: Store) -> TaskBackend:
    """Never reuse an external task number for unrelated local worklogs."""
    backend = settings.task_backend
    team = Workspace(store.path)
    with team.connection(True) as db:
        row = db.execute("SELECT value FROM meta WHERE key='task_backend'").fetchone()
        if row is None:
            legacy = db.execute("""SELECT EXISTS(SELECT 1 FROM task_team)
                OR EXISTS(SELECT 1 FROM worklogs WHERE task IS NOT NULL)
                OR EXISTS(SELECT 1 FROM audit WHERE task_id IS NOT NULL)
                OR EXISTS(SELECT 1 FROM dedupe WHERE task_id IS NOT NULL)""").fetchone()[0]
            previous = "vikunja" if legacy else backend
        else:
            previous = row[0]
        if previous != backend:
            raise RuntimeError(f"Эта база связана с {previous}. Для {backend} укажите отдельный FLOWCI_DATA_DIR.")
        db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('task_backend',?)", (backend,))
    return SQLiteTasks(team) if backend == "sqlite" else VikunjaClient(settings)
