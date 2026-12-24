"""Category values and assignment rules shared by planner clients."""

from collections.abc import Callable
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from assistant_core.domain.events import InvalidOperation
from assistant_core.exceptions import InvalidNoteOperationError, InvalidTaskOperationError


class CategoryInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


class Category(CategoryInput):
    id: int


def validate_event_category(category_id: int | None, category_exists: Callable[[int], bool]) -> None:
    if category_id is not None and not category_exists(category_id):
        raise InvalidOperation("Категория не найдена. Выберите другую категорию или оставьте событие без категории.")


def validate_task_category_id(category_id: int | None) -> None:
    _validate_category_id(category_id, "Task", InvalidTaskOperationError)


def validate_task_category(category_id: int | None, category_exists: Callable[[int], bool] | None) -> None:
    _validate_category_assignment(category_id, category_exists, "Task", InvalidTaskOperationError)


def validate_note_category_id(category_id: int | None) -> None:
    _validate_category_id(category_id, "Note", InvalidNoteOperationError)


def validate_note_category(category_id: int | None, category_exists: Callable[[int], bool] | None) -> None:
    _validate_category_assignment(category_id, category_exists, "Note", InvalidNoteOperationError)


def _validate_category_id(category_id: int | None, entity: str, error: type[Exception]) -> None:
    if category_id is not None and (not isinstance(category_id, int) or isinstance(category_id, bool)):
        raise error(f"{entity} category ID must be an integer or None")


def _validate_category_assignment(category_id: int | None, category_exists: Callable[[int], bool] | None,
                                  entity: str, error: type[Exception]) -> None:
    _validate_category_id(category_id, entity, error)
    if category_id is None:
        return
    if category_exists is None:
        raise error(f"A category lookup is required to assign a {entity.lower()} category")
    if not category_exists(category_id):
        raise error(f"{entity} category not found")
