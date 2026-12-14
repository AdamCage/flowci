"""Общие типы задач FlowCI и внешних адаптеров."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


class TaskError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Task error {status}")
        self.status = status
        self.safe_message = message


@dataclass
class Task:
    id: int
    title: str
    description: str = ""
    due_date: str | None = None
    labels: list[str] = field(default_factory=list)
    priority: int = 0
    done: bool = False
    assignees: list[str] = field(default_factory=list)
    project_id: int = 0


@dataclass
class Comment:
    id: int
    task_id: int
    text: str
    created: str = ""


def marker_matches(description: str, marker: str) -> bool:
    """Маркер совпадает целиком: flowci-event:…-1 не является префиксом …-10."""
    if not description or not marker:
        return False
    pattern = re.compile(rf"(?<![\w:]){re.escape(marker)}(?![\w-])")
    return pattern.search(description) is not None
