from abc import ABC, abstractmethod
from datetime import datetime

from assistant_core.domain.entities.note import Note


class NoteRepository(ABC):
    @abstractmethod
    def insert(self, note: Note) -> None:
        """Insert a new note. Reject an existing ID without replacing it."""

    @abstractmethod
    def get_by_id(self, note_id: str) -> Note | None:
        """Read a note snapshot."""

    @abstractmethod
    def get_list_all(self) -> list[Note]:
        """Read note snapshots for this repository."""

    @abstractmethod
    def update(self, note: Note, *, expected_revision: int) -> Note:
        """Atomically compare and replace a note.

        The replacement must come from the expected revision. Preserve the
        creation date and return the saved note with expected_revision + 1.
        Raise NoteNotFoundError for a missing ID or NoteRevisionConflictError
        for a revision mismatch. A failed operation must leave storage intact.
        """

    @abstractmethod
    def delete_by_id(self, note_id: str, *, expected_revision: int) -> Note:
        """Atomically compare and delete with the same error contract as update."""

    @abstractmethod
    def clear_category(self, category_id: int, *, updated_at: datetime) -> int:
        """Atomically clear matching assignments, bump revisions and return their count.

        Set updated_at on affected notes and preserve all other fields.
        """
