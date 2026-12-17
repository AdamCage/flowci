"""Loopback installer regression checks without modifying any editor settings."""

from http.client import HTTPConnection
from pathlib import Path
import re
import shutil
import threading
from urllib.parse import urlencode

import pytest


@pytest.mark.parametrize("action", ["install", "cancel"])
def test_wizard_last_response_needs_no_running_server(tmp_path, monkeypatch, action):
    from flowci import wizard

    source = Path(wizard.__file__).parent
    for name in ("webui.css", "flowci.svg", "fonts/manrope-cyrillic.woff2", "fonts/manrope-latin.woff2"):
        shutil.copyfile(source / name, tmp_path / Path(name).name)
    monkeypatch.setattr(wizard, "HERE", tmp_path)
    monkeypatch.setattr(wizard, "install_runtime", lambda: None)
    monkeypatch.setattr(wizard.setup, "plan", lambda *_: {})
    applied = []
    monkeypatch.setattr(wizard.setup, "apply", applied.append)
    profile = dict(scope="global", mode="offline", login="anna", project="", agent="codex")
    with wizard.Wizard(profile) as server:
        def request(method="GET", origin=None):
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            connection = HTTPConnection(server.host, timeout=5)
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            if origin:
                headers["Origin"] = origin
            connection.request(method, server.path, urlencode({action: "1"}), headers)
            response = connection.getresponse()
            body = response.read().decode()
            connection.close()
            worker.join(timeout=3)
            assert not worker.is_alive()
            return response, body

        assert request()[0].status == 200
        assert request("POST", "https://example.org")[0].status == 403
        assert not server.done
        response, body = request("POST", "http://" + server.host)
        assert server.done

    assert response.status == 200
    assert applied == ([{}] if action == "install" else [])
    assert ("Агент подключён" if action == "install" else "Установка отменена") in body
    assert "/assets/" not in body
    assert body.count("data:font/woff2;base64,") == 2
    assert 'src="data:image/svg+xml;base64,' in body
    nonce = re.search(r'<style nonce="([^"]+)">', body)[1]
    assert f"style-src 'nonce-{nonce}'" in response.headers["Content-Security-Policy"]


def test_windows_wizard_uses_existing_browser_in_app_mode(tmp_path, monkeypatch):
    from flowci import wizard

    edge = tmp_path / "Microsoft/Edge/Application/msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.touch()
    url = "http://127.0.0.1:12345/test"
    opened = []
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(wizard.sys, "platform", "win32")
    monkeypatch.setattr(wizard.subprocess, "Popen", opened.append)
    monkeypatch.setattr(wizard.os, "startfile", opened.append, raising=False)
    wizard.open_window(url)
    assert opened[0][:2] == [str(edge), "--app=" + url]
    edge.unlink()
    wizard.open_window(url)
    assert opened[1] == url
