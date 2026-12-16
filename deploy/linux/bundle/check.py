"""Fresh Linux installation checks and private configuration generation."""

import base64
import json
from pathlib import Path
import secrets
import socket
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
from dotenv import dotenv_values


def preflight():
    from flowci import __main__, telegram
    from flowci.workspace import password_hash
    from flowci.config import resolve_timezone
    import sqlite3

    assert password_hash("FlowCI-test-check")
    assert sqlite3.connect(":memory:").execute("SELECT 1").fetchone()[0] == 1
    assert resolve_timezone("Europe/Moscow")
    with socket.socket() as sock:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", 8787))
            sock.listen(1)
        except OSError:
            sys.exit("Порт 8787 занят или недоступен. Освободите его перед установкой.")


def configure():
    values = dotenv_values(".env.example")
    values.update(FLOWCI_LAN="1", FLOWCI_TASK_BACKEND="sqlite",
                  FLOWCI_WEB_PASSWORD=secrets.token_urlsafe(21),
                  FLOWCI_INGEST_TOKEN=secrets.token_urlsafe(36),
                  FLOWCI_DATA_DIR="/var/lib/flowci", FLOWCI_WEB_HOST="localhost")
    with Path(".env").open("x", encoding="utf-8") as file:
        for key, value in values.items():
            file.write(f"{key}={value or ''}\n")


def ready(updated=False):
    settings = dotenv_values(".env")
    password = settings["FLOWCI_WEB_PASSWORD"]
    port = settings.get("FLOWCI_INGEST_PORT") or "8787"
    auth = base64.b64encode(f"flowci:{password}".encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(45):
        try:
            url = f"http://127.0.0.1:{port}"
            with opener.open(url + "/health", timeout=2) as response:
                if json.load(response).get("ok") is not True:
                    raise ValueError()
            if updated:
                # The administrator may have replaced the bootstrap password.
                try:
                    opener.open(url + "/tasks", timeout=4).close()
                except urllib.error.HTTPError as error:
                    if error.code == 401:
                        return
                raise ValueError()
            request = urllib.request.Request(url + "/tasks", headers={"Authorization": "Basic " + auth})
            with opener.open(request, timeout=4) as response:
                if b"FlowCI" in response.read():
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    sys.exit("За время проверки FlowCI не подтвердил готовность. Проверьте журнал службы.")


if __name__ == "__main__":
    {"preflight": preflight, "configure": configure, "ready": ready, "updated": lambda: ready(True)}[sys.argv[1]]()
