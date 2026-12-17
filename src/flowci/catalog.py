"""Team project directory and deliberately limited offline snapshots."""

import json
from hashlib import sha256

from flowci.worklog import canonical_repo, repo_key


SCHEMA = """
CREATE TABLE IF NOT EXISTS project_directory(
    project TEXT PRIMARY KEY REFERENCES systems(name),
    aliases TEXT NOT NULL, repositories TEXT NOT NULL, portable INTEGER NOT NULL,
    summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS repository_links(
    repo TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES systems(name),
    author TEXT NOT NULL REFERENCES members(login), label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending_work(
    id TEXT PRIMARY KEY, login TEXT NOT NULL REFERENCES members(login),
    fingerprint TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pending_login ON pending_work(login);
"""


def lines(text, size):
    values = list(dict.fromkeys(x.strip() for x in text.splitlines() if x.strip()))
    if len(values) > 200 or any(len(x) > size or any(ord(c) < 32 for c in x) for x in values):
        raise ValueError(f"Допустимо до 200 строк по {size} символов.")
    return values


def directory(db):
    result = {}
    for row in db.execute("""SELECT name, overview, aliases, repositories, portable, summary
            FROM systems LEFT JOIN project_directory ON project=name ORDER BY systems.id"""):
        result[row["name"]] = dict(name=row["name"], overview=row["overview"],
            aliases=json.loads(row["aliases"] or "[]"), repositories=json.loads(row["repositories"] or "[]"),
            portable=bool(row["portable"]), summary=row["summary"] or "", links=[])
    for row in db.execute("SELECT * FROM repository_links ORDER BY repo"):
        result[row["project"]]["links"].append(dict(row))
    return result


def revision(info):
    return sha256(json.dumps(info, sort_keys=True).encode()).hexdigest()


def snapshot(records, offline=False):
    return [dict(name=p["name"], description=p["summary"] if offline else p["overview"],
                 aliases=p["aliases"], repositories=[repo_key(url) for url in p["repositories"]],
                 saved=[r["repo"] for r in p["links"]] if not offline else [])
            for p in records.values() if not offline or p["portable"]]


def configure(db, name, aliases, repositories, portable, summary, previous):
    current = directory(db)
    if name not in current or (previous is not None and revision(current[name]) != previous):
        raise ValueError("Привязки изменились. Обновите страницу и сравните изменения.")
    names = lines(aliases, 100)
    urls = list(dict.fromkeys(canonical_repo(raw) for raw in lines(repositories, 512)))
    if any(any(c in v for c in "/\\@?#") for v in names):
        raise ValueError("Введите адреса Git в поле репозиториев. Для других названий укажите только текст.")
    if len(summary) > 500:
        raise ValueError("Сократите описание для личного компьютера до 500 символов.")
    keys = {repo_key(url) for url in urls}
    for other in current.values():
        if other["name"] != name and (keys.intersection(repo_key(url) for url in other["repositories"])
                                     or keys.intersection(row["repo"] for row in other["links"])):
            raise ValueError(f'Адрес уже привязан к проекту «{other["name"]}». Сначала удалите прежнюю привязку.')
    db.execute("INSERT OR REPLACE INTO project_directory VALUES(?,?,?,?,?)",
               (name, json.dumps(names), json.dumps(urls), int(portable), summary))


def remember(db, project, repo, hint, login):
    if not repo.startswith("git:"):
        return
    existing = db.execute("SELECT project FROM repository_links WHERE repo=?", (repo,)).fetchone()
    if existing and existing[0] != project:
        raise ValueError("Репозиторий уже связан с другим проектом. Попросите администратора проверить привязки.")
    db.execute("INSERT OR IGNORE INTO repository_links VALUES(?,?,?,?)", (repo, project, login, hint))
