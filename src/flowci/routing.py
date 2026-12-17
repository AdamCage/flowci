"""Plan worklog bindings before writing tasks, including offline imports."""

import re
from difflib import SequenceMatcher

from flowci.catalog import snapshot
from flowci.worklog import match_project
from flowci.formatting import STATUS_TODO
from flowci.workspace import DEFAULT, digest


def normalized(text):
    return " ".join(re.findall(r"[\w]+", text.casefold().replace("ё", "е")))


def suggest(title, tasks):
    """Reuse a unique exact title or a clearly better near match, never a closed task."""
    key = normalized(title)
    scores = []
    for task in tasks:
        other = normalized(task.title)
        if task.done or not other or not key:
            continue
        tokens, words = set(key.split()), set(other.split())
        overlap = len(tokens & words) / len(tokens | words)
        score = 1 if key == other else max(overlap, SequenceMatcher(None, key, other).ratio() if overlap >= .5 else 0)
        if score >= .8:
            scores.append((score, task.id))
    scores.sort(reverse=True)
    if scores and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .08):
        return scores[0][1]
    return None


async def route(ui, login, entries, *, preview=False, fields=None):
    """Serialize with other task edits. Original fingerprints survive manual overrides."""
    async with ui._edit_lock:
        team = ui._team
        originals, repeats = team.fresh(login, entries)
        if not originals:
            return [], repeats, []
        need_tasks = preview or fields is not None or any(e.get("task_title") or e["task_id"] for e in originals)
        tasks = await ui._tasks_store.list_tasks() if need_tasks else []
        ids = {t.id for t in tasks}
        catalog = snapshot(team.directory())
        projects = {p["name"].casefold(): p["name"] for p in catalog}
        links = {repo: p["name"] for p in catalog for repo in p["saved"]}
        pending = []
        bindings = team.assignments()
        options = {}
        for task in tasks:
            options.setdefault(bindings.get(task.id, (DEFAULT,))[0], []).append(task)
        planned, controls = [], []
        for original in originals:
            entry = original.copy()
            key = digest(entry["id"])[:24]
            decision = entry.get("decision", "auto")
            repo = entry.get("repo", "")
            hint = entry.get("hint") or entry["project"]
            selected, reason = match_project(catalog, repo, hint, entry.get("folder", ""))
            group = selected
            if decision in {"manual", "remember", "create"}:
                group = projects.get(entry["project"].casefold(), "")
            elif decision == "defer":
                group = ""
            elif entry["task_id"] and not group:
                group = bindings.get(entry["task_id"], (DEFAULT,))[0]
            elif not hint and not repo and not entry.get("task_title"):
                group = DEFAULT  # Legacy entries with no project field.
            title = entry.get("task_title") or entry["result"].splitlines()[0][:180]
            choice = "auto"
            remember = decision in {"remember", "create"}
            create = decision == "create" and fields is None and not preview
            if fields is not None:
                group = fields.get("project-" + key, group).strip()
                title = " ".join(fields.get("title-" + key, title).split())
                choice = fields.get("task-" + key, "auto" if entry.get("task_title") or entry["task_id"] else "none")
                remember = fields.get("remember-" + key) == "yes"
                create = fields.get("confirm-" + key) == "yes"
                if create:
                    group = fields.get("create-" + key, "").strip()
                    if not group:
                        raise ValueError("Укажите название нового проекта.")
            elif create:
                group = entry["project"]
            if len(group) > 100 or any(ord(c) < 32 for c in group):
                raise ValueError("Укажите проект длиной до 100 символов.")
            project = projects.get(group.casefold(), "")
            if not project and create:
                project = group
                entry["_new_project"] = True
            if not project:
                if group and fields is not None:
                    raise ValueError("Выберите существующий проект или подтвердите создание нового.")
                entry.update(project="", _pending=True, _reason=reason)
                pending.append(entry)
                planned.append(entry)
                controls.append((key, title, [], "auto"))
                continue
            if remember and repo.startswith("git:"):
                if links.setdefault(repo, project) != project:
                    raise ValueError("У репозитория уже есть другая привязка. Снимите отметку или проверьте настройки проекта.")
                entry.update(_remember=True, hint=hint)
            available = options.get(project, [])
            task = entry["task_id"]
            if fields is not None and "task-" + key in fields:
                task = None
            if preview and task and not any(t.id == task for t in available):
                task = None
            if choice == "auto":
                if task is None and (preview or entry.get("task_title") or fields is not None):
                    task = suggest(title, available)
                    if task is None:
                        choice = "new"
            elif choice in ("new", "none"):
                task = None
            elif choice.isascii() and choice.isdigit() and len(choice) <= 10:
                task = int(choice)
            else:
                raise ValueError("Проверьте выбранную задачу.")
            if task is not None and (task not in ids or not any(t.id == task for t in available)):
                raise ValueError(f"Задача #{task} недоступна в проекте «{project}».")
            if choice == "new" and (not title or len(title) > 180):
                raise ValueError("Укажите название новой задачи до 180 символов.")
            entry.update(project=project, task_id=task)
            if choice == "new":
                entry["_create"] = title
            planned.append(entry)
            controls.append((key, title, available, str(task) if task else choice))
        if preview:
            return planned, repeats, controls
        if not ui._local:
            # One marker per proposed task lets retries recover an uncertain external write.
            created = {}
            for entry in planned:
                title = entry.pop("_create", None)
                if title is None:
                    continue
                group = entry["project"]
                signature = (group.casefold(), normalized(title))
                if signature not in created:
                    marker = "flowci-event:work-" + digest(login + ":" + entry["id"])
                    saved = next((t for t in tasks if marker in t.description), None)
                    if saved is None:
                        saved = await ui._tasks_store.create_task(title=title, description="", due_date=None,
                                                                  labels=[STATUS_TODO], event_marker=marker)
                    created[signature] = saved.id
                    ids.add(saved.id)
                    entry["_bind"] = True
                entry["task_id"] = created[signature]
        added, extra = team.record(login, planned, ids, originals=originals)
        return added, repeats + extra, pending
