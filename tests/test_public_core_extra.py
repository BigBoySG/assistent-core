from assistant_core import TaskStatus, create_assistant_core
from assistant_core.infrastructure.persistence.memory.memory_task_repository import MemoryTaskRepository


def test_public_core_can_complete_task_through_tasks_api(core) -> None:
    task = core.tasks.create("Buy milk")

    completed_task = core.tasks.complete(task.id)

    assert completed_task.status == TaskStatus.DONE
    assert completed_task.completed_at is not None
    assert completed_task in core.tasks.get_all()


def test_factory_uses_supplied_task_repository():
    repository = MemoryTaskRepository()
    writer = create_assistant_core(task_repository=repository)
    reader = create_assistant_core(task_repository=repository)
    task = writer.tasks.create("Buy milk")
    assert reader.tasks.get(task.id) == task
