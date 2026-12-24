from collections.abc import Callable

from assistant_core.application.api.events_api import EventsApi
from assistant_core.application.api.tasks_api import TasksApi
from assistant_core.application.services.task_service import TaskService
from assistant_core.core import AssistantCore
from assistant_core.infrastructure.persistence.memory.memory_task_repository import (
    MemoryTaskRepository,
)
from assistant_core.ports.event_schedule_repository import EventScheduleRepository
from assistant_core.ports.task_repository import TaskRepository


def create_assistant_core(
    *,
    task_repository: TaskRepository | None = None,
    event_repository: EventScheduleRepository | None = None,
    category_exists: Callable[[int], bool] | None = None,
) -> AssistantCore:
    if task_repository is None:
        task_repository = MemoryTaskRepository()
    task_service = TaskService(task_repository=task_repository, category_exists=category_exists)
    task_api = TasksApi(task_service=task_service)
    event_api = EventsApi(event_repository) if event_repository is not None else None
    return AssistantCore(tasks=task_api, events=event_api)
