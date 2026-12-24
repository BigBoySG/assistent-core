from datetime import date

from assistant_core.application.dto.task_dto import TaskDTO, tasks_to_dto, task_to_dto
from assistant_core.application.services.task_service import TaskService
from assistant_core.domain.enums import TaskPriority
from assistant_core.domain.task_query import TaskQuery


class TasksApi:
    def __init__(self, task_service: TaskService) -> None:
        self._task_service = task_service

    def create(
            self,
            title: str,
            description: str | None = None,
            priority: TaskPriority = TaskPriority.MEDIUM,
            *,
            due_date: date | None = None,
            category_id: int | None = None,
    ) -> TaskDTO:
        task = self._task_service.create_task(
            title=title,
            description=description,
            priority=priority,
            due_date=due_date,
            category_id=category_id,
        )
        return task_to_dto(task)

    def get(self, task_id: str) -> TaskDTO:
        return task_to_dto(self._task_service.get_task(task_id))

    def get_all(self) -> list[TaskDTO]:
        return tasks_to_dto(self._task_service.get_all_tasks())

    def get_active(self) -> list[TaskDTO]:
        return tasks_to_dto(self._task_service.get_active_tasks())

    def list(self, query: TaskQuery) -> list[TaskDTO]:
        return tasks_to_dto(self._task_service.list_tasks(query))

    def delete(self, task_id: str) -> TaskDTO:
        return task_to_dto(self._task_service.delete_task(task_id))

    def clear(self) -> None:
        self._task_service.delete_all_tasks()

    def complete(self, task_id: str) -> TaskDTO:
        return task_to_dto(self._task_service.complete_task(task_id))

    def reopen(self, task_id: str) -> TaskDTO:
        return task_to_dto(self._task_service.reopen_task(task_id))

    def cancel(self, task_id: str) -> TaskDTO:
        return task_to_dto(self._task_service.cancel_task(task_id))

    def rename(self, task_id: str, new_title: str) -> TaskDTO:
        return task_to_dto(self._task_service.rename_task(task_id, new_title))

    def change_description(
            self,
            task_id: str,
            description: str | None = None
    ) -> TaskDTO:
        return task_to_dto(self._task_service.change_task_description(task_id, description))

    def change_priority(
            self,
            task_id: str,
            priority: TaskPriority
    ) -> TaskDTO:
        return task_to_dto(self._task_service.change_task_priority(task_id, priority))

    def change_due_date(self, task_id: str, due_date: date | None) -> TaskDTO:
        return task_to_dto(self._task_service.change_task_due_date(task_id, due_date))

    def change_category(self, task_id: str, category_id: int | None) -> TaskDTO:
        return task_to_dto(self._task_service.change_task_category(task_id, category_id))
