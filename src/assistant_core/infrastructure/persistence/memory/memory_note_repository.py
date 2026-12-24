from dataclasses import replace
from datetime import datetime
from threading import Lock

from assistant_core.domain.entities.note import Note, validate_note_revision
from assistant_core.exceptions import InvalidNoteOperationError, NoteNotFoundError, NoteRevisionConflictError
from assistant_core.ports.note_repository import NoteRepository


class MemoryNoteRepository(NoteRepository):
    def __init__(self) -> None:
        self._notes: dict[str, Note] = {}
        self._lock = Lock()

    def insert(self, note: Note) -> None:
        with self._lock:
            if note.id in self._notes:
                raise InvalidNoteOperationError(f"Note {note.id} already exists")
            self._notes[note.id] = note

    def get_by_id(self, note_id: str) -> Note | None:
        with self._lock:
            return self._notes.get(note_id)

    def get_list_all(self) -> list[Note]:
        with self._lock:
            return list(self._notes.values())

    def _checked_note(self, note_id: str, expected_revision: int) -> Note:
        validate_note_revision(expected_revision)
        current = self._notes.get(note_id)
        if current is None:
            raise NoteNotFoundError(f"Note {note_id} not found")
        if current.revision != expected_revision:
            raise NoteRevisionConflictError(note_id, expected_revision, current.revision)
        return current

    def update(self, note: Note, *, expected_revision: int) -> Note:
        with self._lock:
            current = self._checked_note(note.id, expected_revision)
            if note.revision != expected_revision:
                raise InvalidNoteOperationError("Replacement must come from the expected note revision")
            saved = replace(note, created_at=current.created_at, revision=current.revision + 1)
            self._notes[note.id] = saved
            return saved

    def delete_by_id(self, note_id: str, *, expected_revision: int) -> Note:
        with self._lock:
            self._checked_note(note_id, expected_revision)
            return self._notes.pop(note_id)

    def clear_category(self, category_id: int, *, updated_at: datetime) -> int:
        with self._lock:
            changes = {
                note.id: replace(note, category_id=None, updated_at=updated_at, revision=note.revision + 1)
                for note in self._notes.values() if note.category_id == category_id
            }
            self._notes.update(changes)
            return len(changes)
