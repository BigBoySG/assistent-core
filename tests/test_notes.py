from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID

import pytest

from assistant_core import (
    InvalidNoteOperationError, MemoryNoteRepository, Note, NoteNotFoundError, NoteQuery, NoteRepository,
    NoteRevisionConflictError, NoteSort, NotesApi, create_assistant_core,
)


def test_draft_markdown_round_trip_and_delete():
    repository = MemoryNoteRepository()
    notes = create_assistant_core(note_repository=repository).notes
    assert isinstance(repository, NoteRepository)
    assert isinstance(notes, NotesApi)
    draft = notes.create()
    assert UUID(draft.id).version == 4
    assert draft.id != notes.create().id
    assert (draft.title, draft.body, draft.category_id, draft.pinned, draft.revision) == ("", "", None, False, 1)
    assert draft.created_at == draft.updated_at
    assert draft.created_at.tzinfo == timezone.utc
    with pytest.raises(FrozenInstanceError):
        draft.body = "Bypass"

    markdown = "# Заголовок\n\n- **пункт**\n\n    отступ  \n\n"
    edited = notes.update(draft.id, title="Запись", body=markdown, expected_revision=1)
    assert notes.get(draft.id) == edited
    assert edited.body == markdown
    retitled = notes.update(draft.id, title="Новое название", expected_revision=2)
    assert retitled.revision == 3
    assert retitled.body == markdown
    assert retitled.updated_at >= draft.updated_at
    cleared = notes.update(draft.id, title="", body="", expected_revision=3)
    assert (cleared.title, cleared.body, cleared.created_at) == ("", "", draft.created_at)
    assert notes.delete(draft.id, expected_revision=4) == cleared
    with pytest.raises(NoteNotFoundError):
        notes.get(draft.id)
    with pytest.raises(NoteNotFoundError):
        notes.delete(draft.id, expected_revision=4)


def test_category_check_is_shared_and_removal_preserves_notes():
    available = {4, 9}
    core = create_assistant_core(category_exists=available.__contains__)
    notes = core.notes
    note = notes.create("One", "# Text", category_id=4, pinned=True)
    another = notes.change_category(notes.create().id, 4, expected_revision=1)
    unaffected = notes.create(category_id=9)
    assert core.tasks.create("Task", category_id=4).category_id == 4
    with pytest.raises(InvalidNoteOperationError, match="category not found"):
        notes.change_category(note.id, 12, expected_revision=1)
    with pytest.raises(InvalidNoteOperationError, match="integer"):
        notes.create(category_id=True)
    assert notes.get(note.id) == note

    available.remove(4)
    assert notes.clear_category(4) == 2
    for snapshot in (note, another):
        remaining = notes.get(snapshot.id)
        assert remaining == replace(snapshot, category_id=None, updated_at=remaining.updated_at,
                                    revision=snapshot.revision + 1)
    assert notes.clear_category(4) == 0
    assert notes.get(unaffected.id) == unaffected
    with pytest.raises(NoteRevisionConflictError):
        notes.update(note.id, body="Stale draft", expected_revision=note.revision)
    assert notes.change_category(unaffected.id, None, expected_revision=1).category_id is None


def test_category_assignment_requires_lookup_but_clear_does_not():
    repository = MemoryNoteRepository()
    notes = create_assistant_core(note_repository=repository).notes
    with pytest.raises(InvalidNoteOperationError, match="lookup is required"):
        notes.create(category_id=4)
    existing = Note(category_id=4)
    repository.insert(existing)
    assert notes.change_category(existing.id, None, expected_revision=1).category_id is None
    assert not create_assistant_core().notes.list()


def test_stale_writes_and_delete_conflict_without_mutation():
    notes = create_assistant_core().notes
    initial = notes.create()
    saved = notes.set_pinned(initial.id, True, expected_revision=1)
    for operation in (
        lambda: notes.update(initial.id, body="stale text", expected_revision=1),
        lambda: notes.change_category(initial.id, None, expected_revision=1),
        lambda: notes.set_pinned(initial.id, False, expected_revision=1),
        lambda: notes.delete(initial.id, expected_revision=1),
        lambda: notes.update(initial.id, title="future", expected_revision=3),
    ):
        with pytest.raises(NoteRevisionConflictError) as conflict:
            operation()
        assert conflict.value.note_id == initial.id
        assert conflict.value.actual_revision == 2
        assert notes.get(initial.id) == saved
    assert notes.set_pinned(initial.id, False, expected_revision=2).pinned is False
    with pytest.raises(InvalidNoteOperationError, match="positive integer"):
        notes.delete(initial.id, expected_revision=True)


def test_repository_compare_and_update_is_atomic_for_two_writers():
    barrier = Barrier(2, timeout=5)

    class ConcurrentRepository(MemoryNoteRepository):
        def update(self, note, *, expected_revision):
            barrier.wait()
            return super().update(note, expected_revision=expected_revision)

    repository = ConcurrentRepository()
    first = create_assistant_core(note_repository=repository).notes
    second = create_assistant_core(note_repository=repository).notes
    original = first.create()

    def save(api, text):
        try:
            return api.update(original.id, body=text, expected_revision=1)
        except NoteRevisionConflictError as conflict:
            return conflict

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(save, api, body) for api, body in [(first, "One"), (second, "Two")]]
        saved, conflict = sorted((result.result(timeout=6) for result in results),
                                 key=lambda result: isinstance(result, NoteRevisionConflictError))
    assert saved.revision == 2
    assert first.get(original.id) == saved
    assert (conflict.expected_revision, conflict.actual_revision) == (1, 2)


@pytest.mark.parametrize(("sort", "expected"), [
    (NoteSort.TITLE, ["b", "a", "c", "d"]),
    (NoteSort.CREATED_ASC, ["a", "b", "d", "c"]),
    (NoteSort.CREATED_DESC, ["b", "a", "c", "d"]),
    (NoteSort.UPDATED_ASC, ["b", "a", "c", "d"]),
    (NoteSort.UPDATED_DESC, ["a", "b", "d", "c"]),
])
def test_sorting_groups_pinned_notes_first(sort, expected):
    repository = MemoryNoteRepository()
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for note_id, title, pinned, created, updated in [
        ("d", "Zulu", False, 0, 4), ("c", "Beta", False, 1, 3),
        ("b", "ALFA", True, 2, 2), ("a", "alfa2", True, 1, 3),
    ]:
        repository.insert(Note(id=note_id, title=title, pinned=pinned, created_at=start + timedelta(days=created),
                               updated_at=start + timedelta(days=updated)))
    notes = create_assistant_core(note_repository=repository).notes
    assert [note.id for note in notes.list(NoteQuery(sort=sort))] == expected


def test_search_title_and_source_markdown_combines_with_category_filters():
    notes = create_assistant_core(category_exists={4, 9}.__contains__).notes
    title_match = notes.create("Привет", "", category_id=4)
    body_match = notes.create("Заголовок", "**ПРИВЕТ**", pinned=True)
    notes.create("Другой", "привет", category_id=9)
    notes.create("Прочее", "", category_id=4)
    assert notes.list(NoteQuery(text=" привет ", category_ids={4})) == [title_match]
    assert notes.list(NoteQuery(text="привет", category_ids={4}, include_uncategorized=True)) == [
        body_match, title_match,
    ]
    assert notes.list(NoteQuery(text="**привет**", include_uncategorized=True)) == [body_match]
    assert notes.list(NoteQuery(category_ids=set())) == []


def test_repository_rejects_duplicate_insert_without_overwriting():
    repository = MemoryNoteRepository()
    original = Note(title="Original")
    repository.insert(original)
    with pytest.raises(InvalidNoteOperationError, match="already exists"):
        repository.insert(replace(original, title="Overwrite"))
    assert repository.get_by_id(original.id) == original


def test_repository_rejects_a_replacement_from_an_older_snapshot():
    repository = MemoryNoteRepository()
    original = Note(title="Original")
    repository.insert(original)
    saved = repository.update(replace(original, title="Current"), expected_revision=1)
    with pytest.raises(InvalidNoteOperationError, match="Replacement"):
        repository.update(replace(original, body="Stale"), expected_revision=saved.revision)
    assert repository.get_by_id(original.id) == saved
