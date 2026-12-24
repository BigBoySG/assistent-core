from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone

from assistant_core.domain.categories import validate_note_category, validate_note_category_id
from assistant_core.domain.entities.note import Note, validate_note_revision
from assistant_core.domain.note_query import NoteQuery
from assistant_core.exceptions import InvalidNoteOperationError, NoteNotFoundError, NoteRevisionConflictError
from assistant_core.ports.note_repository import NoteRepository


class NotesApi:
    def __init__(self, repository: NoteRepository, *,
                 category_exists: Callable[[int], bool] | None = None) -> None:
        self._repository = repository
        self._category_exists = category_exists

    def create(self, title: str = "", body: str = "", *, category_id: int | None = None,
               pinned: bool = False) -> Note:
        validate_note_category(category_id, self._category_exists)
        note = Note(title=title, body=body, category_id=category_id, pinned=pinned)
        self._repository.insert(note)
        return note

    def get(self, note_id: str) -> Note:
        note = self._repository.get_by_id(note_id)
        if note is None:
            raise NoteNotFoundError(f"Note {note_id} not found")
        return note

    def list(self, query: NoteQuery | None = None) -> list[Note]:
        return (query if query is not None else NoteQuery()).select(self._repository.get_list_all())

    def update(self, note_id: str, *, expected_revision: int, title: str | None = None,
               body: str | None = None) -> Note:
        note = self._for_update(note_id, expected_revision)
        return self._update(
            note, title=note.title if title is None else title, body=note.body if body is None else body,
        )

    def change_category(self, note_id: str, category_id: int | None, *, expected_revision: int) -> Note:
        note = self._for_update(note_id, expected_revision)
        validate_note_category(category_id, self._category_exists)
        return self._update(note, category_id=category_id)

    def set_pinned(self, note_id: str, pinned: bool, *, expected_revision: int) -> Note:
        return self._update(self._for_update(note_id, expected_revision), pinned=pinned)

    def delete(self, note_id: str, *, expected_revision: int) -> Note:
        validate_note_revision(expected_revision)
        return self._repository.delete_by_id(note_id, expected_revision=expected_revision)

    def clear_category(self, category_id: int) -> int:
        validate_note_category_id(category_id)
        if category_id is None:
            raise InvalidNoteOperationError("Category ID is required for clearing note assignments")
        return self._repository.clear_category(category_id, updated_at=datetime.now(timezone.utc))

    def _for_update(self, note_id: str, expected_revision: int) -> Note:
        validate_note_revision(expected_revision)
        note = self.get(note_id)
        if note.revision != expected_revision:
            raise NoteRevisionConflictError(note_id, expected_revision, note.revision)
        return note

    def _update(self, note: Note, **changes) -> Note:
        replacement = replace(note, updated_at=datetime.now(timezone.utc), **changes)
        return self._repository.update(replacement, expected_revision=note.revision)
