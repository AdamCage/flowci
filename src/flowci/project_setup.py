"""Portable project installer. Runs on the employee's computer, including offline."""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import worklog  # noqa: E402  (bundled next to this file)


def choose_folder():
    title = "FlowCI — выберите корневую папку проекта"
    if sys.platform == "darwin":
        prompt = 'POSIX path of (choose folder with prompt "' + title + '")'
        result = subprocess.run(["osascript", "-e", prompt], text=True, capture_output=True)
        if result.returncode and "-128" not in result.stderr:
            raise OSError(result.stderr)
        return result.stdout.rstrip("\n")
    if os.name == "nt":
        from ctypes import wintypes as w

        class BrowseInfo(ctypes.Structure):
            _fields_ = [("owner", w.HWND), ("root", ctypes.c_void_p), ("display", w.LPWSTR),
                        ("title", w.LPCWSTR), ("flags", w.UINT), ("callback", ctypes.c_void_p),
                        ("param", w.LPARAM), ("image", ctypes.c_int)]

        shell, ole = ctypes.windll.shell32, ctypes.windll.ole32
        shell.SHBrowseForFolderW.restype = ctypes.c_void_p
        output = ctypes.create_unicode_buffer(260)
        info = BrowseInfo(None, None, output, title, 0x51, None, 0, 0)
        ole.OleInitialize(None)
        try:
            item = shell.SHBrowseForFolderW(ctypes.byref(info))
            if not item:
                return ""
            try:
                if not shell.SHGetPathFromIDListW(ctypes.c_void_p(item), output):
                    raise OSError("Выберите локальную папку с коротким путём.")
                return output.value
            finally:
                ole.CoTaskMemFree(ctypes.c_void_p(item))
        finally:
            ole.OleUninitialize()
    from tkinter import filedialog
    return filedialog.askdirectory(title=title, mustexist=True)


def dialog(text, confirm=False):
    if sys.platform == "darwin":
        buttons = '{"Отмена", "Установить"} default button 2 cancel button 1' if confirm else '{"OK"} default button 1'
        script = 'on run argv\ndisplay dialog (item 1 of argv) with title "FlowCI" buttons ' + buttons + '\nend run'
        return subprocess.run(["osascript", "-e", script, text], capture_output=True).returncode == 0
    if os.name == "nt":
        return ctypes.windll.user32.MessageBoxW(None, text, "FlowCI", 0x10024 if confirm else 0x10040) == 6
    from tkinter import messagebox
    return (messagebox.askyesno if confirm else messagebox.showinfo)("FlowCI", text)


def plan(root, profile):
    """Check all conflicts before modifying the first file."""
    local = root / ".flowci/local"
    changes = {}
    runtime = HERE / "runtime"
    interpreter = local / "runtime/python.exe" if runtime.is_dir() else Path(sys.executable)
    client = local / "worklog.py"
    args = [str(interpreter), str(client)]
    if os.name == "nt":
        command = subprocess.list2cmdline(args)
    else:
        import shlex
        command = shlex.join(args)

    def update(path, content, marker=None):
        if path.is_symlink() or path.resolve() != path or not path.is_relative_to(root):
            raise ValueError(f"В пути есть символическая ссылка. Проверьте {path}")
        original = path.read_bytes() if path.exists() else None
        text = original.decode("utf-8") if original is not None else ""
        if callable(content):
            content = content(text)
        if text == content:
            return
        if marker and text and not text.startswith(marker):
            raise ValueError(f"Файл занят. Сохраните его под другим именем и повторите установку.\n{path}")
        changes[path] = original, content.encode("utf-8")

    def rules(text):
        for known in (worklog.PROJECT_RULES, worklog.OLD_RULES, worklog.RULES, worklog.INSTRUCTIONS):
            if known.strip() in text:
                return text.replace(known.strip(), instructions)
        if "## Результаты работы FlowCI" in text:
            if instructions in text:
                return text
            raise ValueError("Раздел FlowCI в AGENTS.md изменён вручную. Проверьте его перед установкой.")
        return text + ("\n\n" if text else "") + instructions + "\n"

    def profile_text(old):
        if old and json.loads(old).get("format") != "flowci.local/1":
            raise ValueError("В .flowci/local уже есть другой профиль.")
        return worklog.pretty({key: profile[key] for key in ("format", "login", "project", "style")})

    def hooks(text, source):
        data = json.loads(text or "{}")
        if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
            raise ValueError(f"Проверьте hooks.json редактора {source}.")
        for event in (("postToolUse", "stop") if source == "cursor" else ("PostToolUse", "Stop")):
            entries = data.get("hooks", {}).get(event, [])
            if not isinstance(entries, list):
                raise ValueError(f"Проверьте раздел {event} в hooks.json.")
            for entry in list(entries):
                cmds = [entry] if source == "cursor" else entry.get("hooks", [])
                if len(cmds) == 1:
                    cmd = cmds[0].get("command", "").replace("\\", "/")
                    if ".flowci/local/worklog.py" in cmd and cmd.endswith(" hook --source " + source):
                        entries.remove(entry)
        return worklog.hook_config(json.dumps(data), source, command + " hook --source " + source)

    def portable(text):
        if runtime.is_dir():
            return text.replace("py -3", r".\.flowci\local\runtime\python.exe")
        return text

    instructions = portable(worklog.PROJECT_RULES)
    update(local / ".gitignore", lambda text: text if text.strip().splitlines()[-1:] == ["*"] else text + "\n*\n")
    update(local / "settings.json", profile_text)
    update(client, "# FlowCI local client\n" + (HERE / "worklog.py").read_text(encoding="utf-8"),
           "# FlowCI local client\n")
    update(root / ".agents/skills/flowci-report/SKILL.md", portable((HERE / "SKILL.md").read_text(encoding="utf-8")),
           "---\nname: flowci-report\n")
    update(root / "AGENTS.md", rules)
    sources = worklog.AGENTS if profile["agent"] == "all" else (profile["agent"],)
    for source in sources:
        if source == "opencode":
            plugin = worklog.PLUGIN.replace("PYTHON", json.dumps(str(interpreter))).replace(
                "CLIENT_PATH", json.dumps(str(client)))
            update(root / ".opencode/plugins/flowci.js", plugin, "// FlowCI worklog\n")
        elif source in ("cursor", "codex"):
            update(root / ("." + source) / "hooks.json", lambda text: hooks(text, source))
        else:
            raise ValueError("Выберите поддерживаемый редактор.")
    target = local / "runtime"
    if runtime.is_dir():
        if target.is_symlink() or (target.exists() and not (target / ".flowci-runtime").is_file()):
            raise ValueError("Папка .flowci/local/runtime занята.")
        for item in runtime.iterdir():
            path = target / item.name
            if path.is_symlink():
                raise ValueError(f"Проверьте символическую ссылку {path}")
            old = path.read_bytes() if path.exists() else None
            if old != (content := item.read_bytes()):
                changes[path] = old, content
    return changes


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        file.write(content)
    try:
        if path.exists():
            shutil.copymode(path, tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def apply(changes):
    saved = []
    try:
        for path, (before, after) in changes.items():
            if path.resolve() != path or (path.read_bytes() if path.exists() else None) != before:
                raise ValueError(f"Файл изменился. Повторите установку.\n{path}")
            write(path, after)
            saved.append(path)
    except Exception:
        for path in reversed(saved):
            before, after = changes[path]
            if path.read_bytes() == after:
                if before is None:
                    path.unlink()
                else:
                    write(path, before)
        raise


def main():
    profile = json.loads((HERE / "profile.json").read_text(encoding="utf-8"))
    folder = choose_folder()
    if not folder:
        return
    root = Path(folder).resolve()
    if not root.is_dir() or root in (Path.home(), Path(root.anchor), HERE):
        raise ValueError("Выберите папку рабочего проекта.")
    changes = plan(root, profile)
    if not changes:
        dialog("Хук и навык уже установлены. Откройте новую сессию агента.")
        return
    files = sorted({str(p.relative_to(root)) if "runtime" not in p.relative_to(root).parts else
                    ".flowci/local/runtime" for p in changes})
    if dialog(f"Подключить проект «{profile['project']}» для {profile['login']}?\n{root}\n\n" +
              "Будут созданы или обновлены\n" + "\n".join(files), True):
        apply(changes)
        dialog("Хук и навык установлены. Откройте новую сессию агента и подтвердите хук, если потребуется.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        dialog("Установка не завершена.\n" + str(error))
        sys.exit(1)
