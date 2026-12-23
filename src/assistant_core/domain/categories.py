"""Category values and assignment rules shared by planner clients."""

from collections.abc import Callable
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from assistant_core.domain.events import InvalidOperation


class CategoryInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


class Category(CategoryInput):
    id: int


def validate_event_category(category_id: int | None, category_exists: Callable[[int], bool]) -> None:
    if category_id is not None and not category_exists(category_id):
        raise InvalidOperation("Категория не найдена. Выберите другую категорию или оставьте событие без категории.")
