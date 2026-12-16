"""Provision a project and a private book on the newly installed services."""
import datetime
import json
from pathlib import Path
import sqlite3
import sys
import time
import urllib.request
import urllib.error

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(url, token="", method="GET", body=None):
    headers = {"Accept":"application/json","Content-Type":"application/json"}
    if token:
        headers["Authorization"] = token
    req = urllib.request.Request(url, headers=headers, method=method,
        data=json.dumps(body).encode() if body is not None else None)
    with opener.open(req, timeout=10) as response:
        return json.load(response)


def provision(keys, vik="http://127.0.0.1:3456", books="http://127.0.0.1:8086"):
    v = vik + "/api/v1"
    b = books + "/api"
    auth = "Token " + keys["BOOK_ID"] + ":" + keys["BOOK_SECRET"]
    for _ in range(150):
        try:
            api(v + "/info")
            existing = api(b + "/books", auth)["data"]
            break
        except (OSError,ValueError):
            time.sleep(2)
    else:
        sys.exit("Службы не готовы. Проверьте journalctl -u 'flowci-suite-*'.")
    book = next((row for row in existing if row["name"] == "FlowCI"), None)
    if not book:
        book = api(b + "/books", auth, "POST", {"name":"FlowCI"})
    login = api(v + "/login", method="POST", body={"username":"flowci","password":keys["VIK_PASS"]})
    bearer = "Bearer " + login["token"]
    projects = api(v + "/projects", bearer)
    project = next((p for p in projects if p["title"] == "FlowCI"), None)
    if not project:
        project = api(v + "/projects", bearer, "PUT", {"title":"FlowCI"})
    routes = api(v + "/routes", bearer)
    perms = {k:list(routes[k]) for k in ("tasks_comments","tasks_labels","tasks_assignees","labels")}
    perms["projects"] = ["read_all","read_one","users_search","projectusers"]
    perms["tasks"] = ["read","read_all","read_one","create","delete","update"]
    token = api(v + "/tokens", bearer, "PUT", {"title":"FlowCI","permissions":perms,
        "expires_at":(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(days=1825)).isoformat()})
    api(v + f"/projects/{project['id']}/tasks", "Bearer "+token["token"])
    return dict(VIKUNJA_TOKEN=token["token"], VIKUNJA_PROJECT_ID=project["id"], VIKUNJA_URL=vik,
        BOOKSTACK_TOKEN_ID=keys["BOOK_ID"], BOOKSTACK_TOKEN_SECRET=keys["BOOK_SECRET"],
        BOOKSTACK_BOOK_ID=book["id"], BOOKSTACK_URL=books, BOOKSTACK_PUBLISH=1,
        FLOWCI_SUITE_HOST=keys["HOST"])


if __name__ == "__main__":
    root = Path("/opt/flowci-suite")
    keys = dict(line.split("=",1) for line in (root/"credentials").read_text().splitlines())
    data = provision(keys)
    with sqlite3.connect("/var/lib/flowci/flowci.db") as db:
        backend = db.execute("SELECT value FROM meta WHERE key='task_backend'").fetchone()[0]
        if backend == "sqlite":
            empty = not any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                            for table in ("local_tasks","task_team","worklogs","audit","dedupe"))
            if empty:
                backend = "vikunja"
                db.execute("UPDATE meta SET value=? WHERE key='task_backend'",(backend,))
    data.update(FLOWCI_TASK_BACKEND=backend, VIKUNJA_MIRROR=int(backend=="sqlite"), VIKUNJA_PUBLISH=1)
    env = Path("/opt/flowci/.env")
    lines = [line for line in env.read_text().splitlines() if line.partition("=")[0].strip() not in data]
    env.write_text("".join(line+"\n" for line in lines)+"".join(f"{k}={v}\n" for k,v in data.items()))
    print("Vikunja подключена." if backend=="vikunja" else "Сохранены локальные задачи. Новые результаты передаются в Vikunja.")
