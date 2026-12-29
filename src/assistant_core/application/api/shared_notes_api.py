from dataclasses import replace
from datetime import datetime, timezone

from assistant_core.application.object_access import check_revision, require_active, require_object, require_policy
from assistant_core.application.shared_content import delete_object, insert_object, object_repository, promote_object
from assistant_core.domain.categories import validate_note_category
from assistant_core.domain.collaboration import Permission
from assistant_core.domain.entities.note import Note
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.note_query import NoteQuery
from assistant_core.domain.shared_objects import SharedNote
from assistant_core.exceptions import CollaborationNotFoundError


_UNCHANGED = object()


class SharedNotesApi:
    def __init__(self, store, *, category_exists=None):
        self._store = store
        self._category_exists = category_exists

    def create(self, actor_id: str, draft: Note, *, scope_id: str) -> SharedNote:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            validate_note_category(draft.category_id, self._category_exists)
            ref = ObjectRef(scope_id, ObjectKind.NOTE, draft.id)
            return insert_object(session, actor_id, SharedNote(ref, replace(draft, pinned=False, revision=1), actor_id))

    def get(self, actor_id: str, ref: ObjectRef) -> SharedNote:
        with self._store.transaction() as session:
            require_policy(session, actor_id, ref, Permission.VIEW)
            return require_object(session, ref, SharedNote)

    def list_for(self, actor_id: str, query: NoteQuery | None = None) -> list[SharedNote]:
        with self._store.transaction() as session:
            require_active(session, actor_id)
            candidates = {}
            for value in object_repository(session).list_objects(ObjectKind.NOTE):
                policy = session.collaboration.get_policy(value.ref)
                if policy is not None and policy.allows(actor_id, Permission.VIEW):
                    candidates[id(value.note)] = value
            return [candidates[id(note)] for note in (query or NoteQuery()).select(
                item.note for item in candidates.values()
            )]

    def update(self, actor_id: str, ref: ObjectRef, *, expected_revision: int,
               title: str | None = None, body: str | None = None, category_id=_UNCHANGED) -> SharedNote:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.EDIT)
            value = require_object(session, ref, SharedNote)
            check_revision(expected_revision, value.revision)
            if category_id is _UNCHANGED:
                category_id = value.note.category_id
            else:
                validate_note_category(category_id, self._category_exists)
            note = replace(value.note, title=value.note.title if title is None else title,
                           body=value.note.body if body is None else body, category_id=category_id)
            if note == value.note:
                return value
            updated = replace(value, note=replace(note, updated_at=datetime.now(timezone.utc),
                                                   revision=value.revision + 1))
            object_repository(session).replace_object(updated, expected_revision=expected_revision)
            return updated

    def promote(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> SharedNote:
        if ref.kind != ObjectKind.NOTE:
            raise CollaborationNotFoundError("Personal note not found")
        with self._store.transaction(write=True) as session:
            return promote_object(session, actor_id, ref, expected_revision)

    def delete(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.DELETE)
            value = require_object(session, ref, SharedNote)
            check_revision(expected_revision, value.revision)
            delete_object(session, ref, expected_revision)
