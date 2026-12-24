from dataclasses import dataclass
from datetime import date, datetime

from assistant_core.domain.entities.task import Task, is_task_overdue
from assistant_core.domain.enums import TaskStatus


@dataclass(frozen=True)
class TaskDTO:
    id: str
    title: str
    description: str | None
    status: str
    priority: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    due_date: date | None = None
    category_id: int | None = None

    def is_overdue(self, today: date) -> bool:
        return is_task_overdue(TaskStatus(self.status), self.due_date, today)


def task_to_dto(task: Task) -> TaskDTO:
    return TaskDTO(
        id=task.id,
        title=task.title,
        description=task.description,
        status=task.status.value,
        priority=task.priority.value,
        created_at=task.created_at,
        updated_at=task.updated_at,
        completed_at=task.completed_at,
        due_date=task.due_date,
        category_id=task.category_id,
    )


def tasks_to_dto(tasks: list[Task]) -> list[TaskDTO]:
    return [task_to_dto(task) for task in tasks]
