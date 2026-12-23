import pytest

from assistant_core import CategoryInput
from assistant_core.domain.categories import validate_event_category
from assistant_core.domain.events import InvalidOperation


def test_category_input_trims_name_and_accepts_rgb():
    assert CategoryInput(name=" Work ", color="#12aBcF").name == "Work"


def test_event_can_use_only_an_existing_category_or_none():
    available = {4}
    validate_event_category(None, available.__contains__)
    validate_event_category(4, available.__contains__)
    with pytest.raises(InvalidOperation):
        validate_event_category(8, available.__contains__)
