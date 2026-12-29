from dataclasses import replace
from uuid import uuid4

from assistant_core.application.object_access import check_revision, require_active, require_object, require_policy
from assistant_core.application.shared_content import delete_object, insert_object, object_repository
from assistant_core.domain.collaboration import Permission
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.shared_objects import SharedCalendar
from assistant_core.exceptions import InvalidCollaborationOperationError


def _calendar_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise InvalidCollaborationOperationError("Calendar name must contain 1 to 80 characters")
    return name.strip()


class SharedCalendarsApi:
    def __init__(self, store):
        self._store = store

    def create(self, actor_id: str, name: str, *, scope_id: str) -> SharedCalendar:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            ref = ObjectRef(scope_id, ObjectKind.CALENDAR, str(uuid4()))
            return insert_object(session, actor_id, SharedCalendar(ref, _calendar_name(name), actor_id))

    def get(self, actor_id: str, ref: ObjectRef) -> SharedCalendar:
        with self._store.transaction() as session:
            require_policy(session, actor_id, ref, Permission.VIEW)
            return require_object(session, ref, SharedCalendar)

    def list_for(self, actor_id: str) -> list[SharedCalendar]:
        with self._store.transaction() as session:
            require_active(session, actor_id)
            values = []
            for calendar in object_repository(session).list_objects(ObjectKind.CALENDAR):
                policy = session.collaboration.get_policy(calendar.ref)
                if policy is not None and policy.allows(actor_id, Permission.VIEW):
                    values.append(calendar)
            return sorted(values, key=lambda item: (item.name.casefold(), item.ref))

    def rename(self, actor_id: str, ref: ObjectRef, name: str, *, expected_revision: int) -> SharedCalendar:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.MANAGE)
            calendar = require_object(session, ref, SharedCalendar)
            check_revision(expected_revision, calendar.revision)
            name = _calendar_name(name)
            if name == calendar.name:
                return calendar
            updated = replace(calendar, name=name, revision=calendar.revision + 1)
            object_repository(session).replace_object(updated, expected_revision=expected_revision)
            return updated

    def delete(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.DELETE)
            calendar = require_object(session, ref, SharedCalendar)
            check_revision(expected_revision, calendar.revision)
            repository = object_repository(session)
            if any(event.calendar == ref for kind in (ObjectKind.EVENT, ObjectKind.EVENT_SERIES)
                   for event in repository.list_objects(kind)):
                raise InvalidCollaborationOperationError("Move the events before deleting the calendar")
            delete_object(session, ref, expected_revision)
