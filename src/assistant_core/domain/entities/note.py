from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from assistant_core.domain.categories import validate_note_category_id
from assistant_core.exceptions import InvalidNoteOperationError


@dataclass(frozen=True)
class Note:
    title: str = ""
    body: str = ""
    id: str = field(default_factory=lambda: str(uuid4()))
    category_id: int | None = None
    pinned: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime | None = None
    revision: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not isinstance(self.body, str):
            raise InvalidNoteOperationError("Note title and body must be strings")
        if not isinstance(self.pinned, bool):
            raise InvalidNoteOperationError("Pinned must be a boolean")
        validate_note_category_id(self.category_id)
        validate_note_revision(self.revision)
        if self.updated_at is None:
            object.__setattr__(self, "updated_at", self.created_at)


def validate_note_revision(revision: int) -> None:
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise InvalidNoteOperationError("Note revision must be a positive integer")
