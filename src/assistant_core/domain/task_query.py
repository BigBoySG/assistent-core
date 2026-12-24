from collections.abc import Iterable
from datetime import date, datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from assistant_core.domain.entities.task import Task
from assistant_core.domain.enums import TaskPriority, TaskStatus


class TaskDueFilter(str, Enum):
    TODAY = "today"
    UPCOMING = "upcoming"
    OVERDUE = "overdue"
    NO_DUE_DATE = "no_due_date"


class TaskSort(str, Enum):
    NEWEST = "newest"
    OLDEST = "oldest"
    PRIORITY = "priority"
    TITLE = "title"
    DUE_ASC = "due_asc"
    DUE_DESC = "due_desc"


_PRIORITY_ORDER = {TaskPriority.HIGH: 0, TaskPriority.MEDIUM: 1, TaskPriority.LOW: 2}


def _created_at(task: Task) -> datetime:
    created_at = task.created_at
    if created_at.utcoffset() is None:
        return created_at.replace(tzinfo=timezone.utc)
    return created_at.astimezone(timezone.utc)


def _due_order(task: Task, *, descending: bool = False) -> tuple[bool, int]:
    if task.due_date is None:
        return True, 0
    ordinal = task.due_date.toordinal()
    return False, -ordinal if descending else ordinal


class TaskQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    category_ids: frozenset[StrictInt] | None = None
    include_uncategorized: bool = False
    due: TaskDueFilter | None = None
    today: date | None = Field(default=None, strict=True)
    sort: TaskSort = TaskSort.NEWEST

    @model_validator(mode="after")
    def require_date_for_relative_due_filter(self):
        if self.due in (TaskDueFilter.TODAY, TaskDueFilter.UPCOMING, TaskDueFilter.OVERDUE) and self.today is None:
            raise ValueError("A calendar date is required for this due filter")
        return self

    def _matches_category(self, task: Task) -> bool:
        if self.category_ids is None and not self.include_uncategorized:
            return True
        if task.category_id is None:
            return self.include_uncategorized
        return self.category_ids is not None and task.category_id in self.category_ids

    def _matches_due(self, task: Task) -> bool:
        if self.due is None:
            return True
        if task.status != TaskStatus.ACTIVE:
            return False
        if self.due == TaskDueFilter.NO_DUE_DATE:
            return task.due_date is None
        if task.due_date is None or self.today is None:
            return False
        if self.due == TaskDueFilter.TODAY:
            return task.due_date == self.today
        if self.due == TaskDueFilter.UPCOMING:
            return task.due_date > self.today
        return task.is_overdue(self.today)

    def select(self, tasks: Iterable[Task]) -> list[Task]:
        selected = sorted((
            task for task in tasks
            if (self.status is None or task.status == self.status)
            and (self.priority is None or task.priority == self.priority)
            and self._matches_category(task)
            and self._matches_due(task)
        ), key=lambda task: task.id)
        selected.sort(key=_created_at, reverse=self.sort != TaskSort.OLDEST)

        if self.sort == TaskSort.PRIORITY:
            selected.sort(key=lambda task: _PRIORITY_ORDER[task.priority])
        elif self.sort == TaskSort.TITLE:
            selected.sort(key=lambda task: task.title.casefold())
        elif self.sort == TaskSort.DUE_ASC:
            selected.sort(key=_due_order)
        elif self.sort == TaskSort.DUE_DESC:
            selected.sort(key=lambda task: _due_order(task, descending=True))
        return selected
