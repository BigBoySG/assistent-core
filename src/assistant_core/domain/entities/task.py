from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from uuid import uuid4

from assistant_core.domain.categories import validate_task_category_id
from assistant_core.domain.enums import TaskPriority, TaskStatus
from assistant_core.exceptions import InvalidTaskOperationError


def _validate_date(value: date, name: str) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidTaskOperationError(f"{name} must be a calendar date")


def _validate_due_date(due_date: date | None) -> None:
    if due_date is not None:
        _validate_date(due_date, "Task due date")


def is_task_overdue(status: TaskStatus, due_date: date | None, today: date) -> bool:
    _validate_date(today, "Today")
    return status == TaskStatus.ACTIVE and due_date is not None and due_date < today


@dataclass
class Task:
    title: str
    id: str = field(default_factory=lambda: str(uuid4()))
    description: str | None = None
    status: TaskStatus = TaskStatus.ACTIVE
    priority: TaskPriority = TaskPriority.MEDIUM
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None
    updated_at: datetime | None = None
    due_date: date | None = None
    category_id: int | None = None

    def __post_init__(self) -> None:
        if self.title.strip() == "":
            raise InvalidTaskOperationError("Title cannot be empty")

        self.title = self.title.strip()

        if self.updated_at is None:
            self.updated_at = self.created_at

        if self.description is not None:
            self.description = self.description.strip() or None

        if not isinstance(self.status, TaskStatus):
            raise InvalidTaskOperationError("Task status must be of type TaskStatus")

        if not isinstance(self.priority, TaskPriority):
            raise InvalidTaskOperationError("Task priority must be of type TaskPriority")

        _validate_due_date(self.due_date)
        validate_task_category_id(self.category_id)

    def _touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc)

    def _ensure_editable(self) -> None:
        if self.status == TaskStatus.DONE:
            raise InvalidTaskOperationError("Task is already done, task uneditable")
        if self.status == TaskStatus.CANCELLED:
            raise InvalidTaskOperationError("Task is already cancelled, task uneditable")

    def complete(self) -> None:
        if self.status == TaskStatus.CANCELLED:
            raise InvalidTaskOperationError("Task was cancelled")
        if self.status == TaskStatus.DONE:
            return
        self.status = TaskStatus.DONE

        now = datetime.now(timezone.utc)
        self.completed_at = now
        self.updated_at = now

    def reopen(self) -> None:
        self.status = TaskStatus.ACTIVE
        self._touch()
        self.completed_at = None

    def cancel(self) -> None:
        if self.status == TaskStatus.DONE:
            raise InvalidTaskOperationError("Cannot cancel completed task")
        self._touch()
        self.status = TaskStatus.CANCELLED

    def rename(self, new_name: str) -> None:
        self._ensure_editable()
        if not new_name.strip():
            raise InvalidTaskOperationError("Task name cannot be empty")
        self._touch()
        self.title = new_name.strip()

    def change_description(self, new_description: str | None = None) -> None:
        self._ensure_editable()
        self._touch()
        if new_description is None:
            self.description = None
            return
        if new_description.strip() == "":
            self.description = None
            return
        self.description = new_description.strip()

    def change_priority(self, new_priority: TaskPriority) -> None:
        self._ensure_editable()
        if not isinstance(new_priority, TaskPriority):
            raise InvalidTaskOperationError("Task priority must be of type TaskPriority")
        self._touch()
        self.priority = new_priority

    def change_due_date(self, due_date: date | None) -> None:
        self._ensure_editable()
        _validate_due_date(due_date)
        self.due_date = due_date
        self._touch()

    def change_category(self, category_id: int | None) -> None:
        self._ensure_editable()
        validate_task_category_id(category_id)
        self.category_id = category_id
        self._touch()

    def is_overdue(self, today: date) -> bool:
        return is_task_overdue(self.status, self.due_date, today)
