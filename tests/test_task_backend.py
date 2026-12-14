from contextlib import closing
from dataclasses import replace

import pytest

from flowci.agent import TaskAgent
from flowci.formatting import STATUS_DOING, STATUS_LABELS, STATUS_TODO
from flowci.store import Store
from flowci.task_backend import SQLiteTasks, open_tasks
from flowci.tasks import TaskError
from flowci.vikunja import VikunjaClient
from tests.fakes import FakeLLM, decision, make_settings


@pytest.fixture
def local(tmp_path):
    settings = make_settings(tmp_path, vikunja_token="", vikunja_project_id=None)
    store = Store(settings.db_path)
    backend = open_tasks(settings, store)
    assert isinstance(backend, SQLiteTasks)
    try:
        yield settings, store, backend
    finally:
        store.close()


async def test_local_tasks_reopen_and_conflict(local):
    settings, store, backend = local
    team = backend.team
    team.save_project("API", "")
    team.save_member("ira", "Ирина Юдина", "member-password", create=True)
    spec = dict(title="Проверить сборку", description="Описание", labels=[STATUS_TODO, "Сегодня"],
                priority=2, due_date="2026-12-10", event_marker="flowci-event:a1",
                binding=("API", "ira", None))
    task = await backend.create_task(**spec)
    assert await backend.create_task(**spec) == task
    assert await backend.find_task_by_marker("flowci-event:a") is None
    assert await backend.find_task_by_marker("flowci-event:a1") == task
    assert task.assignees == ["ira"]
    comment = await backend.add_comment(task.id, "Готово")
    saved = await backend.update_task(task.id, priority=4, header={"next_step": "Проверка"},
                                      label_group=STATUS_LABELS, label_value=STATUS_DOING, expected_task=task)
    assert saved.labels == ["Сегодня", STATUS_DOING]
    assert saved.due_date == task.due_date
    assert "Проверка" in saved.description and "Описание" in saved.description
    with pytest.raises(TaskError) as err:
        await backend.update_task(task.id, title="Потерянное изменение", expected_task=task)
    assert err.value.status == 409
    await backend.aclose()
    new = open_tasks(settings, store)
    assert await new.list_tasks() == [saved]
    assert await new.list_comments(task.id) == [comment]
    assert await new.find_user("ИРИНА ЮДИНА") == await new.find_user("ira")
    await new.assign_me(task.id)
    assert new.team.assignments()[task.id] == ("API", "flowci", None)
    await new.assign_user(task.id, await new.find_user("ira"))
    assert new.team.assignments()[task.id] == ("API", "ira", None)
    assert (await new.update_task(task.id, set_due_date=True)).due_date is None


async def test_hierarchy_and_invalid_assignments_are_atomic(local):
    _, _, backend = local
    fields = dict(title="Задача", description="", labels=[STATUS_TODO], due_date=None)
    with pytest.raises(ValueError):
        await backend.create_task(**fields, binding=("Нет такого проекта", "", None))
    assert await backend.list_tasks() == []
    parent = await backend.create_task(**fields)
    child = await backend.create_task(**fields, binding=("FlowCI", "", parent.id))
    with pytest.raises(ValueError):
        await backend.update_task(parent.id, title="Не сохранить", binding=("FlowCI", "", child.id))
    assert await backend.get_project_task(parent.id) == parent
    await backend.delete_task(parent.id)
    assert await backend.get_project_task(parent.id) is None
    assert backend.team.assignments()[child.id][2] is None
    assert (await backend.create_task(**fields)).id > child.id


async def test_agent_creates_real_task_with_comments_and_no_network(local):
    settings, store, backend = local
    llm = FakeLLM(decision(action="create", payload={
        "title": "Сравнить эмбеддинги", "assignee": "я", "due_date": "2026-11-20",
        "comment": "Собрать метрики", "comment_kind": "факт",
    }))
    agent = TaskAgent(settings, store, backend, llm)
    for _ in range(2):
        result = await agent.handle("Сравни эмбеддинги до 20 ноября", source="cli", deduplication_key="test-key")
        assert result.ok
    assert len(await backend.list_tasks()) == 1
    assert len(await backend.list_comments(result.task_id)) == 1
    assert backend.team.assignments()[result.task_id][1] == "flowci"


async def test_backend_choice_and_protection(local, tmp_path):
    settings, store, _ = local
    with pytest.raises(RuntimeError, match="FLOWCI_DATA_DIR"):
        open_tasks(replace(settings, vikunja_token="external"), store)
    legacy = make_settings(tmp_path / "legacy")
    with closing(Store(legacy.db_path)) as db:
        db.audit("web", "update", 12, "Карточка обновлена")
        with pytest.raises(RuntimeError, match="FLOWCI_DATA_DIR"):
            open_tasks(replace(legacy, flowci_task_backend="sqlite"), db)
        external = open_tasks(legacy, db)
        assert isinstance(external, VikunjaClient)
        await external.aclose()
