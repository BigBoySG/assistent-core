from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from assistant_core import (
    Task, TaskDTO, TaskDueFilter, TaskPriority, TaskQuery, TaskRepository, TaskSort, TasksApi,
    TaskStatus, create_assistant_core,
)
from assistant_core.exceptions import InvalidTaskOperationError, TaskNotFoundError


TODAY = date(2028, 2, 29)
YESTERDAY = date(2028, 2, 28)
TOMORROW = date(2028, 3, 1)


def titles(tasks):
    return [task.title for task in tasks]


def test_due_date_and_category_can_be_set_changed_and_cleared():
    checked_ids = []

    def category_exists(category_id):
        checked_ids.append(category_id)
        return category_id in {7, 9}

    tasks = create_assistant_core(category_exists=category_exists).tasks
    task = tasks.create("Первая задача", due_date=YESTERDAY, category_id=7)
    assert isinstance(tasks, TasksApi)
    assert isinstance(task, TaskDTO)
    assert (task.due_date, task.category_id) == (YESTERDAY, 7)
    assert tasks.change_due_date(task.id, TOMORROW).due_date == TOMORROW
    assert tasks.change_category(task.id, 9).category_id == 9
    assert tasks.change_due_date(task.id, None).due_date is None
    assert tasks.change_category(task.id, None).category_id is None
    assert (tasks.get(task.id).due_date, tasks.get(task.id).category_id) == (None, None)
    assert checked_ids == [7, 9]


def test_unknown_category_leaves_repository_unchanged():
    tasks = create_assistant_core(category_exists=lambda category_id: category_id == 7).tasks
    with pytest.raises(InvalidTaskOperationError, match="category not found"):
        tasks.create("Unknown category", category_id=8)
    assert not tasks.get_all()
    task = tasks.create("Known category", category_id=7)
    with pytest.raises(InvalidTaskOperationError, match="category not found"):
        tasks.change_category(task.id, 8)
    assert tasks.get(task.id) == task


def test_assignment_requires_lookup_but_clearing_does_not():
    tasks = create_assistant_core().tasks
    with pytest.raises(InvalidTaskOperationError, match="lookup is required"):
        tasks.create("With category", category_id=7)
    task = tasks.create("Without category")
    with pytest.raises(InvalidTaskOperationError, match="lookup is required"):
        tasks.change_category(task.id, 7)
    assert tasks.change_category(task.id, None).category_id is None


@pytest.mark.parametrize("due_date", [datetime(2028, 2, 29), datetime(2028, 2, 29, tzinfo=timezone.utc), "2028-02-29"])
def test_due_date_rejects_time_and_text(due_date):
    tasks = create_assistant_core().tasks
    with pytest.raises(InvalidTaskOperationError, match="calendar date"):
        tasks.create("Bad date", due_date=due_date)
    task = tasks.create("Keep the original date", due_date=TODAY)
    with pytest.raises(InvalidTaskOperationError, match="calendar date"):
        tasks.change_due_date(task.id, due_date)
    assert tasks.get(task.id) == task


@pytest.mark.parametrize("category_id", [True, "7"])
def test_category_id_must_be_an_integer(category_id):
    tasks = create_assistant_core(category_exists=lambda _: True).tasks
    task = tasks.create("No category")
    with pytest.raises(InvalidTaskOperationError, match="integer"):
        tasks.change_category(task.id, category_id)
    with pytest.raises(InvalidTaskOperationError, match="integer"):
        tasks.create("Bad category", category_id=category_id)
    assert tasks.get(task.id) == task


@pytest.mark.parametrize("action", ["complete", "cancel"])
def test_closed_tasks_retain_fields_and_cannot_be_edited_until_reopened(action):
    tasks = create_assistant_core(category_exists=lambda _: True).tasks
    task = tasks.create("Past due", due_date=YESTERDAY, category_id=7)
    assert task.is_overdue(TODAY)
    closed = getattr(tasks, action)(task.id)
    assert (closed.due_date, closed.category_id) == (YESTERDAY, 7)
    assert not closed.is_overdue(TODAY)
    with pytest.raises(InvalidTaskOperationError):
        tasks.change_due_date(task.id, None)
    with pytest.raises(InvalidTaskOperationError):
        tasks.change_category(task.id, None)
    assert tasks.get(task.id) == closed
    reopened = tasks.reopen(task.id)
    assert reopened.is_overdue(TODAY)
    assert (reopened.due_date, reopened.category_id) == (YESTERDAY, 7)


def test_new_mutations_keep_not_found_error():
    tasks = create_assistant_core().tasks
    with pytest.raises(TaskNotFoundError):
        tasks.change_due_date("missing", TODAY)
    with pytest.raises(TaskNotFoundError):
        tasks.change_category("missing", None)


def test_overdue_depends_on_explicit_calendar_date():
    task = Task("Due on leap day", due_date=TODAY)
    assert not task.is_overdue(YESTERDAY)
    assert not task.is_overdue(TODAY)
    assert task.is_overdue(TOMORROW)
    assert not Task("No due date").is_overdue(TOMORROW)
    with pytest.raises(InvalidTaskOperationError, match="calendar date"):
        task.is_overdue(datetime(2028, 3, 1))


@pytest.mark.parametrize(("due", "expected"), [
    (TaskDueFilter.TODAY, "Today"),
    (TaskDueFilter.UPCOMING, "Tomorrow"),
    (TaskDueFilter.OVERDUE, "Yesterday"),
    (TaskDueFilter.NO_DUE_DATE, "Without date"),
])
def test_due_filters_only_include_active_tasks(due, expected):
    tasks = create_assistant_core().tasks
    for title, due_date in [("Yesterday", YESTERDAY), ("Today", TODAY),
                            ("Tomorrow", TOMORROW), ("Without date", None)]:
        tasks.create(title, due_date=due_date)
        tasks.complete(tasks.create("Completed", due_date=due_date).id)
        tasks.cancel(tasks.create("Cancelled", due_date=due_date).id)

    query = TaskQuery(due=due) if due == TaskDueFilter.NO_DUE_DATE else TaskQuery(due=due, today=TODAY)
    assert titles(tasks.list(query)) == [expected]
    assert not tasks.list(query.model_copy(update={"status": TaskStatus.DONE}))


@pytest.mark.parametrize("due", [TaskDueFilter.TODAY, TaskDueFilter.UPCOMING, TaskDueFilter.OVERDUE])
def test_relative_query_requires_explicit_date(due):
    with pytest.raises(ValidationError, match="calendar date is required"):
        TaskQuery(due=due)
    with pytest.raises(ValidationError):
        TaskQuery(due=due, today=datetime(2028, 2, 29))


def test_query_combines_filters_and_distinguishes_uncategorized_tasks():
    tasks = create_assistant_core(category_exists=lambda _: True).tasks
    tasks.create("Selected", priority=TaskPriority.HIGH, category_id=7, due_date=TODAY)
    tasks.create("Another category", priority=TaskPriority.HIGH, category_id=8, due_date=TODAY)
    tasks.create("No category", priority=TaskPriority.HIGH, due_date=TODAY)
    tasks.create("Another priority", category_id=7, due_date=TODAY)
    tasks.create("Another date", category_id=7, priority=TaskPriority.HIGH, due_date=TOMORROW)
    tasks.complete(tasks.create("Done", category_id=7, priority=TaskPriority.HIGH, due_date=TODAY).id)
    tasks.cancel(tasks.create("Cancelled", category_id=7).id)

    query = TaskQuery(status=TaskStatus.ACTIVE, priority=TaskPriority.HIGH, category_ids={7},
                      due=TaskDueFilter.TODAY, today=TODAY)
    assert titles(tasks.list(query)) == ["Selected"]
    with_uncategorized = query.model_copy(update={"include_uncategorized": True})
    assert set(titles(tasks.list(with_uncategorized))) == {"Selected", "No category"}
    assert titles(tasks.list(TaskQuery(include_uncategorized=True))) == ["No category"]
    assert not tasks.list(TaskQuery(category_ids=set()))
    assert titles(tasks.list(TaskQuery(status=TaskStatus.DONE, category_ids={7, 8}))) == ["Done"]
    assert titles(tasks.list(TaskQuery(status=TaskStatus.CANCELLED))) == ["Cancelled"]
    assert len(tasks.list(TaskQuery())) == 7


class LegacyTaskRepository(TaskRepository):
    """Implements the six methods required by the 0.2.0 port."""

    def __init__(self):
        self.tasks = {}

    def save(self, task):
        self.tasks[task.id] = replace(task)

    def get_by_id(self, task_id):
        task = self.tasks.get(task_id)
        return replace(task) if task is not None else None

    def get_list_all(self):
        return [replace(task) for task in self.tasks.values()]

    def get_list_active(self):
        return [task for task in self.get_list_all() if task.status == TaskStatus.ACTIVE]

    def delete_by_id(self, task_id):
        return self.tasks.pop(task_id, None)

    def delete_all(self):
        self.tasks.clear()


def test_legacy_adapter_and_positional_calls_still_work():
    repository = LegacyTaskRepository()
    created = datetime(2000, 1, 1, tzinfo=timezone.utc)
    repository.save(Task("Old", "old", None, TaskStatus.ACTIVE, TaskPriority.LOW, created, None, created))
    tasks = create_assistant_core(task_repository=repository).tasks
    old_dto = TaskDTO("old", "Old", None, "active", "low", created, created, None)
    assert tasks.get("old") == old_dto
    assert tasks.list(TaskQuery(due=TaskDueFilter.NO_DUE_DATE)) == [old_dto]
    new_task = tasks.create("New", "Description", TaskPriority.HIGH)
    assert tasks.get_all() == [old_dto, new_task]
    assert tasks.get_active() == [old_dto, new_task]
    tasks.change_due_date(new_task.id, TOMORROW)
    assert tasks.get(new_task.id).due_date == TOMORROW
    assert titles(tasks.list(TaskQuery(status=TaskStatus.ACTIVE))) == ["New", "Old"]
    assert tasks.delete("old") == old_dto
    tasks.clear()
    assert not tasks.get_all()


@pytest.mark.parametrize(("sort", "expected"), [
    (TaskSort.NEWEST, ["c", "a", "b", "d"]),
    (TaskSort.OLDEST, ["d", "a", "b", "c"]),
    (TaskSort.PRIORITY, ["a", "b", "c", "d"]),
    (TaskSort.TITLE, ["b", "a", "c", "d"]),
    (TaskSort.DUE_ASC, ["a", "b", "d", "c"]),
    (TaskSort.DUE_DESC, ["d", "a", "b", "c"]),
])
def test_sorting_is_stable_and_undated_tasks_are_last_for_due_sort(sort, expected):
    repository = LegacyTaskRepository()
    created = datetime(2028, 1, 1, tzinfo=timezone.utc)
    task_data = [
        ("d", "zulu", TaskPriority.LOW, TOMORROW, created - timedelta(days=1)),
        ("b", "ALFA", TaskPriority.HIGH, TODAY, created.replace(tzinfo=None)),
        ("c", "beta", TaskPriority.MEDIUM, None, created + timedelta(days=1)),
        ("a", "Alfa2", TaskPriority.HIGH, TODAY, created),
    ]
    for task_id, title, priority, due_date, created_at in task_data:
        repository.save(Task(id=task_id, title=title, priority=priority, due_date=due_date, created_at=created_at))
    tasks = create_assistant_core(task_repository=repository).tasks

    assert [task.id for task in tasks.list(TaskQuery(sort=sort))] == expected
