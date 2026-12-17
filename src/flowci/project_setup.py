"""Portable project installer. Runs on the employee's computer, including offline."""

import ctypes
import json
import os
import shutil
import re
from urllib.parse import urlsplit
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

        # The shell writes into pszDisplayName. A c_wchar_p structure field
        # cannot accept the writable array returned by create_unicode_buffer.
        writable_text = ctypes.POINTER(ctypes.c_wchar)

        class BrowseInfo(ctypes.Structure):
            _fields_ = [("owner", w.HWND), ("root", ctypes.c_void_p), ("display", writable_text),
                        ("title", w.LPCWSTR), ("flags", w.UINT), ("callback", ctypes.c_void_p),
                        ("param", w.LPARAM), ("image", ctypes.c_int)]

        shell, ole = ctypes.windll.shell32, ctypes.windll.ole32
        shell.SHBrowseForFolderW.restype = ctypes.c_void_p
        output = ctypes.create_unicode_buffer(w.MAX_PATH)
        info = BrowseInfo(None, None, output, title, 0x51, None, 0, 0)
        if ole.OleInitialize(None) < 0:
            raise OSError("Не удалось открыть окно выбора папки. Запустите FlowCI.exe заново.")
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


def plan(root, profile, python=None):
    """Check all conflicts before modifying the first file."""
    machine = profile.get("scope") == "global"
    local = root / (".flowci/agent" if machine else ".flowci/local")
    changes = {}
    runtime = HERE / "runtime"
    interpreter = local / "runtime/python.exe" if runtime.is_dir() else (python or Path(sys.executable))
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
        for known in (worklog.RULES_050, worklog.PREVIOUS_RULES, worklog.PROJECT_RULES, worklog.OLD_RULES, worklog.RULES, worklog.INSTRUCTIONS):
            for variant in (portable(known), known):
                if variant.strip() in text:
                    return text.replace(variant.strip(), instructions)
        # Old installers embedded the absolute Python path. Only replace an
        # exact generated block, allowing that single command to have changed.
        block = re.search(r"<!-- flowci-worklog:start -->.*?<!-- flowci-worklog:end -->", text, re.S)
        if block:
            previous = block.group()
            cmd = re.search(r"`([^`\n]*?worklog[.]py) --json", previous)
            if cmd:
                template = previous.replace(cmd[1], "python3 .flowci/local/worklog.py")
                for known in (worklog.RULES_050, worklog.PROJECT_RULES):
                    if template == known.strip().replace("Для Windows используй py -3. ", ""):
                        return text.replace(previous, instructions, 1)
        if "## Результаты работы FlowCI" in text:
            if instructions in text:
                return text
            raise ValueError("Раздел FlowCI в AGENTS.md изменён вручную. Проверьте его перед установкой.")
        return text + ("\n\n" if text else "") + instructions + "\n"

    def profile_text(old):
        if old and json.loads(old).get("format") != "flowci.local/1":
            raise ValueError("В .flowci/local уже есть другой профиль.")
        return worklog.pretty(dict({key: profile[key] for key in ("format", "login", "project", "style")}, mode=profile.get("mode", "offline"), catalog=profile.get("catalog", [])))

    def hooks(text, source):
        data = json.loads(text or "{}")
        if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
            raise ValueError(f"Проверьте hooks.json редактора {source}.")
        for event in (("sessionStart", "beforeSubmitPrompt", "postToolUse", "stop") if source == "cursor" else ("UserPromptSubmit", "PostToolUse", "Stop")):
            entries = data.get("hooks", {}).get(event, [])
            if not isinstance(entries, list):
                raise ValueError(f"Проверьте раздел {event} в hooks.json.")
            for entry in list(entries):
                cmds = [entry] if source == "cursor" else entry.get("hooks", [])
                if len(cmds) == 1:
                    cmd = cmds[0].get("command", "").replace("\\", "/")
                    if any(f".flowci/{d}/worklog.py" in cmd for d in ("local","agent")) and cmd.endswith(" hook --source " + source):
                        entries.remove(entry)
        return worklog.hook_config(json.dumps(data), source, command + " hook --source " + source)

    def portable(text):
        return text.replace("python3 .flowci/local/worklog.py", command).replace("Для Windows используй py -3. ", "")

    instructions = portable(worklog.PROJECT_RULES)
    update(local / ".gitignore", lambda text: text if text.strip().splitlines()[-1:] == ["*"] else text + "\n*\n")
    update(local / "settings.json", profile_text)
    update(client, "# FlowCI local client\n" + (HERE / "worklog.py").read_text(encoding="utf-8"),
           "# FlowCI local client\n")
    update(root / ".agents/skills/flowci-report/SKILL.md", portable((HERE / "SKILL.md").read_text(encoding="utf-8")),
           "---\nname: flowci-report\n")
    if not machine:
        update(root / "AGENTS.md", rules)
    sources = worklog.AGENTS if profile["agent"] == "all" else (profile["agent"],)
    for source in sources:
        if machine and source in ("codex", "opencode"):
            update(root / (".codex" if source == "codex" else ".config/opencode") / "AGENTS.md", rules)
        if source == "opencode":
            plugin = worklog.PLUGIN.replace("PYTHON", json.dumps(str(interpreter))).replace(
                "CLIENT_PATH", json.dumps(str(client)))
            update(root / (".config/opencode/plugins/flowci.js" if machine else ".opencode/plugins/flowci.js"), plugin, "// FlowCI worklog\n")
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


def ask(label, default="", secret=False):
    if sys.platform == "darwin":
        script = ('on run argv\ntext returned of (display dialog (item 1 of argv) with title "FlowCI" '
                  'default answer (item 2 of argv)' + (" with hidden answer" if secret else "") + ')\nend run')
        cmd = ["osascript", "-e", script, label, default]
    elif os.name == "nt":
        # The embedded Windows runtime has no Tcl/Tk.
        script = """
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form -Property @{Text='FlowCI'; Width=500; Height=165; StartPosition='CenterScreen'}
$l = New-Object Windows.Forms.Label -Property @{Text=$env:FLOWCI_LABEL; Left=12; Top=10; Width=455}
$t = New-Object Windows.Forms.TextBox -Property @{Left=12; Top=38; Width=455; Text=$env:FLOWCI_DEFAULT}
$t.UseSystemPasswordChar = $env:FLOWCI_HIDE -eq '1'
$b = New-Object Windows.Forms.Button -Property @{Text='OK'; Left=382; Top=76; DialogResult='OK'}
$f.Controls.AddRange(@($l,$t,$b))
$f.AcceptButton=$b
if($f.ShowDialog() -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Console]::Write($t.Text)}
"""
        return subprocess.run(["powershell.exe","-NoProfile","-STA","-Command",script],
            env=dict(os.environ, FLOWCI_LABEL=label, FLOWCI_DEFAULT=default, FLOWCI_HIDE=str(int(secret))),
            capture_output=True, check=True).stdout.decode("utf-8-sig").strip()
    else:
        from tkinter.simpledialog import askstring
        return (askstring("FlowCI", label, initialvalue=default, show="*" if secret else "") or "").strip()
    return subprocess.run(cmd, text=True, capture_output=True).stdout.strip()


def main():
    profile = json.loads((HERE / "profile.json").read_text(encoding="utf-8"))
    if not re.fullmatch(worklog.LOGIN, profile["login"]):
        raise ValueError("Проверьте логин в профиле.")
    machine = profile.get("scope") == "global"
    folder = Path.home() if machine else choose_folder()
    if not folder:
        return
    root = Path(folder).resolve()
    if not root.is_dir() or (not machine and root in (Path.home(), Path(root.anchor), HERE)):
        raise ValueError("Выберите папку рабочего проекта.")
    changes = plan(root, profile)
    online = profile.get("mode") == "online"
    label = "все проекты" if machine else "проект «" + profile["project"] + "»"
    note = "Результаты сохраняются только на этом компьютере."
    if online:
        url = ask("Адрес FlowCI в рабочей сети", profile.get("url", "")).rstrip("/")
        if not url:
            return
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment or any(c.isspace() for c in url)):
            raise ValueError("Проверьте адрес FlowCI.")
        token = ask("Персональный ключ агента из профиля FlowCI", secret=True)
        if not token:
            return
        path = worklog.connection_path(root, profile["login"], machine)
        if path.resolve() != path or (not machine and path.is_relative_to(root)):
            raise ValueError("Для ключа нужна личная папка вне проекта.")
        changes[path] = (path.read_bytes() if path.exists() else None,
                         worklog.pretty(dict(FLOWCI_URL=url, FLOWCI_WORK_TOKEN=token)).encode())
        note = f"Результаты будут автоматически отправляться на {url}."
    if not changes:
        dialog("Хук и навык уже установлены. Откройте новую сессию агента.")
        return
    files = sorted({str(p.relative_to(root)) if p.is_relative_to(root) else str(p)
                    for p in changes if "runtime" not in p.parts})
    if dialog(f"Подключить {label} для {profile['login']}?\n{root}\n{note}\n\n" +
              "Будут созданы или обновлены\n" + "\n".join(files), True):
        apply(changes)
        dialog("Хук и навык установлены. Откройте новую сессию агента и подтвердите хук, если потребуется.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        dialog("Установка не завершена.\n" + str(error))
        sys.exit(1)
