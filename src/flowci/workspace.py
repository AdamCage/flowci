"""Данные команды в той же SQLite, что и журнал FlowCI."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flowci import catalog
from flowci.worklog import LOGIN

DEFAULT = "FlowCI"


def password_hash(password: str, salt: str = "") -> str:
    if not 10 <= len(password) <= 256:
        raise ValueError("Пароль должен содержать от 10 до 256 символов.")
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**15, r=8, p=3, maxmem=67108864)
    return salt + ":" + digest.hex()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Workspace:
    def __init__(self, path: Path, bootstrap_password: str = ""):
        self.path = path
        self.targets = set()
        self.wake = None
        self._bootstrap = bootstrap_password.encode()
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS members(
                login TEXT PRIMARY KEY, name TEXT NOT NULL, password TEXT, active INTEGER DEFAULT 1,
                token TEXT UNIQUE);
            INSERT OR IGNORE INTO members(login,name) VALUES('flowci','Администратор');
            CREATE TABLE IF NOT EXISTS web_sessions(
                hash TEXT PRIMARY KEY, login TEXT NOT NULL REFERENCES members(login), expires INTEGER NOT NULL);
            CREATE TRIGGER IF NOT EXISTS expire_sessions AFTER UPDATE OF password, active ON members
            WHEN OLD.password IS NOT NEW.password OR NEW.active=0
            BEGIN DELETE FROM web_sessions WHERE login=NEW.login; END;
            CREATE TABLE IF NOT EXISTS systems(
                id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, overview TEXT DEFAULT '');
            INSERT OR IGNORE INTO systems(name) VALUES('FlowCI');
            CREATE TABLE IF NOT EXISTS task_team(
                task INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES systems(name),
                owner TEXT REFERENCES members(login), parent INTEGER);
            CREATE TABLE IF NOT EXISTS worklogs(
                id TEXT PRIMARY KEY, login TEXT NOT NULL REFERENCES members(login),
                day TEXT NOT NULL, minutes INTEGER NOT NULL, project TEXT NOT NULL REFERENCES systems(name),
                task INTEGER, source TEXT NOT NULL, result TEXT NOT NULL, topic TEXT NOT NULL,
                documentation TEXT NOT NULL, fingerprint TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS deliveries(
                entry TEXT REFERENCES worklogs(id), target TEXT, PRIMARY KEY(entry,target));
            CREATE INDEX IF NOT EXISTS work_day ON worklogs(day, login);
            CREATE INDEX IF NOT EXISTS work_project ON worklogs(project, day);
            CREATE INDEX IF NOT EXISTS work_task ON worklogs(task);
            """)
            db.executescript(catalog.SCHEMA)
        # Older installations have only the built-in administrator.
        with self.connection(True) as db:
            if "admin" not in {row["name"] for row in db.execute("PRAGMA table_info(members)")}:
                db.execute("ALTER TABLE members ADD COLUMN admin INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE members SET admin=1 WHERE login='flowci' AND admin=0")

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def rows(self, sql, *args):
        with self.connection() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def members(self):
        return {r["login"]: r for r in self.rows("SELECT login,name,active,admin FROM members ORDER BY name")}

    def projects(self):
        return {r["name"]: r for r in self.rows("SELECT * FROM systems ORDER BY id")}

    def directory(self):
        with self.connection() as db:
            return catalog.directory(db)

    def configure(self, name, *, aliases="", repositories="", portable=False, summary="", previous=None, remove=()):
        with self.connection(True) as db:
            catalog.configure(db, name, aliases, repositories, portable, summary, previous)
            db.executemany("DELETE FROM repository_links WHERE project=? AND repo=?", [(name, key) for key in remove])

    def pending(self, login):
        return [json.loads(row["payload"]) for row in self.rows(
            "SELECT payload FROM pending_work WHERE login=? ORDER BY rowid DESC", login)]

    def save_project(self, name, overview, previous=None, *, mapping=None):
        if not name or len(name) > 100 or len(overview) > 12000:
            raise ValueError("Укажите название до 100 символов и описание до 12 000 символов.")
        with self.connection(True) as db:
            if previous is None:
                if any(row[0].casefold() == name.casefold() for row in db.execute("SELECT name FROM systems")):
                    raise ValueError("Проект с таким названием уже есть.")
                db.execute("INSERT INTO systems(name,overview) VALUES(?,?)", (name, overview))
                if mapping:
                    catalog.configure(db, name, previous=None, **mapping)
            else:
                row = db.execute("SELECT overview FROM systems WHERE name=?", (name,)).fetchone()
                if not row or digest(row[0]) != previous:
                    raise ValueError("Описание изменилось. Откройте страницу заново и сравните версии.")
                db.execute("UPDATE systems SET overview=? WHERE name=?", (overview, name))

    def _matches(self, login, password, stored):
        if login == "flowci" and stored is None:
            return bool(self._bootstrap) and hmac.compare_digest(self._bootstrap, password.encode())
        if not stored or not 10 <= len(password) <= 256:
            return False
        return hmac.compare_digest(stored, password_hash(password, stored.split(":")[0]))

    def authenticate(self, login, password):
        rows = self.rows("SELECT password FROM members WHERE login=? AND active=1", login)
        return bool(rows) and self._matches(login, password, rows[0]["password"])

    def change_password(self, login, current, new, confirmation):
        rows = self.rows("SELECT password FROM members WHERE login=? AND active=1", login)
        if not rows or not self._matches(login, current, rows[0]["password"]):
            raise ValueError("Неверный текущий пароль. Попробуйте ещё раз.")
        if new != confirmation:
            raise ValueError("Новые пароли не совпадают. Введите их ещё раз.")
        if new == current:
            raise ValueError("Новый пароль должен отличаться от текущего.")
        hashed = password_hash(new)
        with self.connection(True) as db:
            changed = db.execute("""UPDATE members SET password=?, token=NULL
                WHERE login=? AND active=1 AND password IS ?""", (hashed, login, rows[0]["password"]))
            if not changed.rowcount:
                raise ValueError("Данные учётной записи изменились. Войдите заново.")

    def save_member(self, login, name, password, active=True, *, create=False, admin=False, actor="flowci"):
        if not re.fullmatch(LOGIN, login) or login == "flowci" or not name or len(name) > 80:
            raise ValueError("Проверьте имя и логин. Используйте строчные латинские буквы и цифры.")
        hashed = password_hash(password) if password or create else None
        with self.connection(True) as db:
            if login == actor or not db.execute(
                "SELECT 1 FROM members WHERE login=? AND active=1 AND admin=1", (actor,)
            ).fetchone():
                raise PermissionError
            if create:
                if db.execute("SELECT 1 FROM members WHERE login=?", (login,)).fetchone():
                    raise ValueError("Этот логин уже занят.")
                db.execute("INSERT INTO members(login,name,password,admin) VALUES(?,?,?,?)",
                           (login, name, hashed, admin))
            else:
                changed = db.execute("""UPDATE members SET name=?, active=?, admin=?, password=coalesce(?,password),
                    token=CASE WHEN ? OR NOT ? THEN NULL ELSE token END WHERE login=?""",
                    (name, active, admin, hashed, bool(hashed), active, login))
                if not changed.rowcount:
                    raise ValueError("Участник не найден.")

    def rotate_token(self, login, revoke=False):
        token = "" if revoke else secrets.token_urlsafe(32)
        with self.connection(True) as db:
            db.execute("UPDATE members SET token=? WHERE login=? AND active=1",
                       (digest(token) if token else None, login))
        return token

    def token_owner(self, token):
        rows = self.rows("SELECT login FROM members WHERE active=1 AND token=?", digest(token))
        return rows[0]["login"] if rows else None

    def assignments(self):
        return {r["task"]: (r["project"], r["owner"] or "", r["parent"])
                for r in self.rows("SELECT * FROM task_team")}

    def assign(self, task, project, owner, parent, *, check=False):
        with self.connection(True) as db:
            self.assign_in(db, task, project, owner, parent, check=check)

    @staticmethod
    def assign_in(db, task, project, owner, parent, *, check=False):
        if not db.execute("SELECT 1 FROM systems WHERE name=?", (project,)).fetchone():
            raise ValueError("Выберите проект из списка.")
        if owner and not db.execute("SELECT 1 FROM members WHERE login=? AND active=1", (owner,)).fetchone():
            old = db.execute("SELECT owner FROM task_team WHERE task=?", (task,)).fetchone()
            if not old or old[0] != owner:
                raise ValueError("Выберите активного участника.")
        if db.execute("SELECT 1 FROM task_team WHERE parent=? AND project<>?", (task, project)).fetchone():
            raise ValueError("Перед переносом отвяжите подзадачи от этой задачи.")
        seen = {task}
        cursor = parent
        while cursor:
            if cursor in seen:
                raise ValueError("Задача не может быть вложена в себя или в свою подзадачу.")
            seen.add(cursor)
            row = db.execute("SELECT project,parent FROM task_team WHERE task=?", (cursor,)).fetchone()
            group, cursor = tuple(row) if row else (DEFAULT, None)
            if group != project:
                raise ValueError("У родительской задачи и подзадачи должен быть один проект.")
        if not check:
            db.execute("INSERT OR REPLACE INTO task_team VALUES(?,?,?,?)", (task, project, owner or None, parent))

    @staticmethod
    def fingerprint(login, item):
        return digest(json.dumps([login, item], sort_keys=True, ensure_ascii=False))

    def fresh(self, login, entries):
        pending, seen = [], {}
        with self.connection() as db:
            for entry in entries:
                key = entry["id"]
                existing = db.execute("SELECT fingerprint FROM worklogs WHERE id=?", (key,)).fetchone()
                before = existing[0] if existing else seen.get(key)
                after = self.fingerprint(login, entry)
                held = db.execute("SELECT fingerprint FROM pending_work WHERE id=?", (key,)).fetchone()
                if held and held[0] != after:
                    raise ValueError("Идентификатор совпал с записью, ожидающей выбора проекта.")
                if before and before != after:
                    raise ValueError("Идентификатор совпал с другой записью. Проверьте содержимое файла.")
                if not before:
                    pending.append(entry)
                    seen[key] = after
        return pending, len(entries) - len(pending)

    def record(self, login, entries, task_ids, *, preview=False, originals=None):
        """One transaction for a whole batch. A conflicting retry never changes history."""
        added, duplicates = [], 0
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM members WHERE login=? AND active=1", (login,)).fetchone():
                raise ValueError("Учётная запись отключена.")
            projects = {row[0].casefold(): row[0] for row in db.execute("SELECT name FROM systems")}
            created = {}
            for i, item in enumerate(entries):
                fingerprint = self.fingerprint(login, originals[i] if originals is not None else item)
                existing = db.execute("SELECT fingerprint FROM worklogs WHERE id=?", (item["id"],)).fetchone()
                if existing:
                    if existing[0] != fingerprint:
                        raise ValueError("Идентификатор совпал с другой записью. Проверьте содержимое файла.")
                    duplicates += 1
                    continue
                held = db.execute("SELECT fingerprint FROM pending_work WHERE id=?", (item["id"],)).fetchone()
                if held and held[0] != fingerprint:
                    raise ValueError("Идентификатор уже занят.")
                if originals is not None and item.get("_pending"):
                    db.execute("INSERT OR IGNORE INTO pending_work VALUES(?,?,?,?)",
                               (item["id"], login, fingerprint, json.dumps(originals[i], ensure_ascii=False)))
                    continue
                if held:
                    db.execute("DELETE FROM pending_work WHERE id=?", (item["id"],))
                task = item["task_id"]
                project = projects.get(item["project"].casefold()) if item["project"] else None
                if item["project"] and not project and originals is not None and item.get("_new_project"):
                    project = item["project"]
                    db.execute("INSERT INTO systems(name) VALUES(?)", (project,))
                    projects[project.casefold()] = project
                if item["project"] and not project:
                    raise ValueError(f'Создайте проект «{item["project"]}» или исправьте название.')
                if originals is not None and item.get("_remember"):
                    catalog.remember(db, project, item["repo"], item["hint"], login)
                if originals is not None and item.get("_create"):
                    from flowci.routing import normalized
                    from flowci.formatting import STATUS_TODO
                    title = item["_create"]
                    key = (project, normalized(title))
                    if key not in created:
                        cursor = db.execute("""INSERT INTO local_tasks(title,description,labels,priority,done,event_marker)
                            VALUES(?, '', ?, 0, 0, ?)""", (title, json.dumps([STATUS_TODO]),
                            "flowci-event:work-" + digest(login + ":" + item["id"])))
                        created[key] = cursor.lastrowid
                        self.assign_in(db, cursor.lastrowid, project, login, None)
                    task = created[key]
                    task_ids.add(task)
                if task:
                    if originals is not None and item.get("_bind"):
                        self.assign_in(db, task, project, login, None)
                    if task not in task_ids:
                        raise ValueError(f"Задача #{task} недоступна. Проверьте номер.")
                    binding = db.execute("SELECT project FROM task_team WHERE task=?", (task,)).fetchone()
                    group = binding[0] if binding else DEFAULT
                    if project and group != project:
                        raise ValueError(f"Задача #{task} относится к проекту «{group}».")
                    project = group
                project = project or DEFAULT
                db.execute("INSERT INTO worklogs VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                    item["id"], login, item["date"], item["minutes"], project, task, item["source"],
                    item["result"], item["topic"], item["documentation"], fingerprint))
                for target in self.targets:
                    if (target == "vikunja" and task) or (target == "bookstack" and item["topic"]):
                        db.execute("INSERT INTO deliveries VALUES(?,?)", (item["id"], target))
                added.append(dict(item, project=project, task_id=task))
            if preview:
                db.rollback()
        if added and not preview and self.wake:
            self.wake()
        return added, duplicates

    def logs(self, *, start="0001-01-01", end="9999-12-31", login="", project="", task=None):
        sql = "SELECT * FROM worklogs WHERE day BETWEEN ? AND ?"
        args = [start, end]
        for field, value in (("login", login), ("project", project), ("task", task)):
            if value:
                sql += f" AND {field}=?"
                args.append(value)
        return self.rows(sql + " ORDER BY day DESC, rowid DESC", *args)
