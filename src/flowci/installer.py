"""Personal, offline setup packages for editor hooks and the FlowCI skill."""

from html import escape
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

BASE = Path(__file__).parent
WINDOWS_RUNTIME = BASE.parents[1] / "data" / "flowci-windows-python.zip"
PLATFORMS = {"windows": "FlowCI.cmd", "mac": "FlowCI.command", "linux": "FlowCI.sh"}


def package(login, project, agent, style, platform):
    if platform not in PLATFORMS or agent not in {"cursor", "opencode", "codex", "all"} or style not in {"brief", "full"}:
        raise ValueError("Выберите систему, редактор и формат отчёта.")
    profile = dict(format="flowci.local/1", login=login, project=project, agent=agent, style=style)
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
        def add(name, content, executable=False):
            entry = ZipInfo("FlowCI-setup/" + name)
            entry.create_system = 3
            entry.external_attr = (0o100755 if executable else 0o100644) << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED)

        add("profile.json", json.dumps(profile, ensure_ascii=False))
        add("worklog.py", (BASE / "worklog.py").read_bytes())
        add("install.py", (BASE / "project_setup.py").read_bytes())
        add("SKILL.md", (BASE / "skills/flowci-report/SKILL.md").read_bytes())
        if platform == "windows":
            python = "py -3"
            if WINDOWS_RUNTIME.is_file():
                with ZipFile(WINDOWS_RUNTIME) as runtime:
                    for name in runtime.namelist():
                        if Path(name).name == name:
                            add("runtime/" + name, runtime.read(name))
                add("runtime/.flowci-runtime", "FlowCI\n")
                python = r"runtime\python.exe"
            launcher = ('@echo off\r\nchcp 65001 >nul\r\npushd "%~dp0" || exit /b 1\r\n'
                        + python + ' -X utf8 install.py\r\nif errorlevel 1 pause\r\npopd\r\n')
        else:
            launcher = '''#!/bin/sh
cd "$(dirname "$0")" || exit 1
exec python3 -X utf8 install.py
'''
        add(PLATFORMS[platform], launcher, True)
    return buf.getvalue()


def panel(login, projects):
    win = "Windows x64 со встроенным Python" if WINDOWS_RUNTIME.is_file() else "Windows с Python 3.11+"
    return f'''<section class="guide">
        <p>Подключите проект один раз. Агент будет вести локальный журнал и по вашей просьбе вернёт отчёт в чат.</p>
        <form class="edit-form" action="/agents" method="get">
        <div class="edit-grid" id="settings" data-login="{escape(login)}">
        <label>Проект<select name="project">{projects}</select></label>
        <label>Агент<select name="agent"><option value="codex">Codex</option><option value="cursor">Cursor</option>
        <option value="opencode">OpenCode</option><option value="all">Все три</option></select></label>
        <label>Описание результата<select name="style"><option value="full">Подробное</option><option value="brief">Краткое</option></select></label>
        <label>Компьютер разработчика<select name="platform" id="platform">
        <option value="windows">Windows</option><option value="mac">macOS</option><option value="linux">Linux</option></select></label>
        </div>
        <button class="button" name="offline" value="1">Скачать установщик</button>
        <small>Архив для {escape(login)}. Его можно перенести на личный ноутбук.</small></form>
        <h2>Как подключить папку</h2>
        <ol class="setup-steps">
        <li>Распакуйте ZIP на компьютере, где работаете с агентом.</li>
        <li>Откройте <strong id="launcher">FlowCI.cmd</strong> и выберите корневую папку проекта в системном окне. Подтвердите изменения.</li>
        <li>Откройте новую сессию. Разрешите хук, если редактор запросит подтверждение.</li></ol>
        <details><summary>Требования и файлы проекта</summary>
        <p>{win}. Для macOS и Linux нужен Python 3.11 или новее. Для Linux также нужен Tk.
        На macOS откройте FlowCI.command, на Linux — FlowCI.sh.</p>
        <p>Установщик добавит навык в .agents/skills, правила учёта в AGENTS.md, хук в настройки редактора и клиент в .flowci/local. Хук записывает тип действия и время. Агент сохраняет факты и оценку активных минут.</p></details>
        <h2>Как получить отчёт</h2>
        <p>Попросите агента подвести итоги за день. Он вернёт JSON по этому проекту или ссылку на файл.
        Перенесите его в рабочую сеть и <a href="/import">проверьте перед импортом</a>.</p></section>'''
