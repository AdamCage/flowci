"""Personal, offline setup packages for editor hooks and the FlowCI skill."""

from html import escape
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

BASE = Path(__file__).parent
WINDOWS_RUNTIME = BASE.parents[1] / "data" / "flowci-windows-python.zip"
DESKTOP = BASE / "desktop" if (BASE / "desktop").is_dir() else WINDOWS_RUNTIME.parent / "desktop"
PLATFORMS = {"windows": ("exe", "application/vnd.microsoft.portable-executable"),
             "mac": ("dmg", "application/x-apple-diskimage"), "linux": ("zip", "application/zip")}


def package(login, project, agent, style, platform, scope="project", mode="offline", url="", catalog=None):
    if platform not in PLATFORMS or agent not in {"cursor", "opencode", "codex", "all"} or style not in {"brief", "full"}:
        raise ValueError("Выберите систему, редактор и формат отчёта.")
    if scope not in {"project","global"} or mode not in {"online","offline"}:
        raise ValueError("Проверьте режим подключения.")
    profile = dict(scope=scope, mode=mode, url=url if mode == "online" else "", format="flowci.local/1", login=login, project=project, agent=agent, style=style)
    if scope == "global" and mode == "offline":
        profile["catalog"] = catalog or []
    raw = json.dumps(profile, ensure_ascii=False).encode()
    if platform != "linux" and not (DESKTOP / ("setup.dmg" if platform == "mac" else "launcher.exe")).is_file():
        raise ValueError("На сервере нет файлов установщика. Установите актуальное обновление FlowCI.")
    if platform == "mac":
        marker = b"FLOWCI-PROFILE-060".ljust(2**20, b" ")
        if len(raw) > len(marker):
            raise ValueError("Справочник превышает 1 МиБ. Сократите описания для личных компьютеров.")
        image = (DESKTOP / "setup.dmg").read_bytes()
        if image.count(marker) != 1:
            raise ValueError("Образ установщика повреждён.")
        return image.replace(marker, raw.ljust(len(marker), b" "), 1)
    buf = BytesIO()
    if platform == "windows":
        buf.write((DESKTOP / "launcher.exe").read_bytes())
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
        def add(name, content, executable=False):
            entry = ZipInfo("FlowCI-setup/" + name)
            entry.create_system = 3
            entry.external_attr = (0o100755 if executable else 0o100644) << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED)

        add("profile.json", raw)
        add("worklog.py", (BASE / "worklog.py").read_bytes())
        add("project_setup.py" if platform == "windows" else "install.py", (BASE / "project_setup.py").read_bytes())
        add("SKILL.md", (BASE / "skills/flowci-report/SKILL.md").read_bytes())
        if platform == "windows":
            if not WINDOWS_RUNTIME.is_file():
                raise ValueError("Установите компонент Python для Windows на сервере.")
            with ZipFile(WINDOWS_RUNTIME) as runtime:
                for name in runtime.namelist():
                    if Path(name).name == name:
                        add("runtime/" + name, runtime.read(name))
            add("runtime/.flowci-runtime", "FlowCI\n")
            for name in ("wizard.py", "webui.css", "flowci.svg",
                         "fonts/manrope-cyrillic.woff2", "fonts/manrope-latin.woff2", "fonts/OFL-Manrope.txt"):
                add(Path(name).name, (BASE/name).read_bytes())
        else:
            launcher = '''#!/bin/sh
cd "$(dirname "$0")" || exit 1
exec python3 -X utf8 install.py
'''
            add("FlowCI.sh", launcher, True)
    return buf.getvalue()


def panel(login, projects):

    return f'''<section class="guide">
        <p>«Все проекты» подключает текущие и будущие папки. Агент сверит репозиторий с проектами команды и уточнит выбор при сомнениях. Для постоянной привязки одной папки выберите её проект.</p>
        <form class="edit-form" action="/agents" method="get">
        <div class="edit-grid" id="settings" data-login="{escape(login)}">
        <label>Где вести учёт<select name="project"><option value="">Все проекты</option>{projects}</select></label>
        <label>Как передавать результаты<select name="mode"><option value="offline">Личный компьютер · JSON</option>
        <option value="online">Рабочий · автоотправка</option></select></label>
        <label>Агент<select name="agent"><option value="codex">Codex</option><option value="cursor">Cursor</option>
        <option value="opencode">OpenCode</option><option value="all">Все три</option></select></label>
        <label>Описание результата<select name="style"><option value="full">Подробное</option><option value="brief">Краткое</option></select></label>
        <label>Компьютер разработчика<select name="platform" id="platform">
        <option value="windows">Windows</option><option value="mac">macOS</option><option value="linux">Linux</option></select></label>
        </div>
        <button class="button" name="offline" value="1">Скачать установщик</button>
        <small>Установщик для {escape(login)}. Личного ключа в нём нет.</small></form>
        <h2>Подключение</h2>
        <ol class="setup-steps">
        <li><strong id="launcher">Запустите скачанный файл EXE.</strong> При подключении одного проекта выберите его папку.</li>
        <li>На рабочем компьютере проверьте адрес и вставьте <a href="/account">ключ из профиля</a>. Для личного компьютера ключ не нужен.</li>
        <li>Подтвердите изменения и откройте новую сессию. Разрешите хук, если редактор запросит подтверждение.</li></ol>
        <details><summary>Системные требования и файлы</summary>
        <p>Windows x64 и macOS 12+ (Intel и Apple Silicon) включают Python. На Mac мастер откроется в окне FlowCI. На Windows он использует отдельное окно Edge или Chrome, а при их отсутствии откроет браузер по умолчанию. На Linux нужны Python 3.11+ и Tk.</p>
        <p>Для всех проектов хук, навык и клиент устанавливаются в домашней папке пользователя. Для личного компьютера справочник включает только разрешённые администратором проекты. В режиме одного проекта клиент хранится в .flowci/local. Ключ остаётся в личной папке .flowci/connections.</p></details>
        <h2>Отчёт с личного компьютера</h2>
        <p>Попросите агента подвести итоги за день. Перенесите JSON в рабочую сеть и <a href="/import">проверьте проекты и задачи перед импортом</a>.</p></section>'''
