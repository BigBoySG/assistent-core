from dataclasses import replace

from assistant_core.application.object_access import check_revision, delete_access, reconcile_access, require_active
from assistant_core.domain.collaboration import AccessPolicy, Permission
from assistant_core.domain.event_changes import exception_values
from assistant_core.domain.events import EventInput, EventSchedule
from assistant_core.domain.links import ObjectKind
from assistant_core.domain.shared_objects import SharedEvent, SharedNote
from assistant_core.exceptions import CollaborationNotFoundError, InvalidCollaborationOperationError


def object_repository(session):
    if session.objects is None:
        raise InvalidCollaborationOperationError("Shared object storage is unavailable")
    return session.objects


def insert_object(session, actor_id, value):
    require_active(session, actor_id)
    if session.collaboration.get_policy(value.ref) is not None:
        raise InvalidCollaborationOperationError("Object identity already exists")
    object_repository(session).insert_object(value)
    session.collaboration.save_policy(AccessPolicy(value.ref, actor_id))
    return value


def delete_object(session, ref, expected_revision):
    delete_access(session, ref)
    object_repository(session).delete_object(ref, expected_revision=expected_revision)
    reconcile_access(session)


def personal_snapshot(session, actor_id, ref):
    promotion = session.object_promotion
    snapshot = promotion.load_personal_object(actor_id, ref) if promotion is not None else None
    if snapshot is None or snapshot.ref != ref or snapshot.created_by != actor_id:
        return None
    if isinstance(snapshot, SharedNote):
        return snapshot if ref.kind == ObjectKind.NOTE and snapshot.note.id == ref.object_id else None
    if isinstance(snapshot, SharedEvent) and ref.kind in (ObjectKind.EVENT, ObjectKind.EVENT_SERIES):
        return snapshot
    return None


def promote_object(session, actor_id, ref, expected_revision):
    require_active(session, actor_id)
    value = personal_snapshot(session, actor_id, ref)
    if value is None:
        raise CollaborationNotFoundError("Personal object not found")
    check_revision(expected_revision, value.revision)
    if isinstance(value, SharedNote):
        value = replace(value, note=replace(value.note, pinned=False, category_id=None, revision=value.revision + 1))
    else:
        standalone = tuple(replace(row, category_id=None) for row in value.schedule.standalone)
        segments = tuple(replace(row, category_id=None) for row in value.schedule.segments)
        by_id = {row.id: row for row in segments}
        exceptions = tuple((by_id[row.id], _promoted_exception(item)) for row, item in value.schedule.exceptions)
        value = replace(value, schedule=EventSchedule(standalone, segments, exceptions),
                        calendar=None, revision=value.revision + 1)
    session.object_promotion.finish_object_promotion(actor_id, ref, expected_revision=expected_revision)
    return insert_object(session, actor_id, value)


def _promoted_exception(item):
    if item.replacement is None:
        return item
    fields = {key: value for key, value in item.replacement.items() if key != "category_id"}
    return replace(item, replacement=exception_values(EventInput(**fields)))


def event_view(session, actor_id, value):
    if value.calendar is not None:
        calendar = session.collaboration.get_policy(value.calendar)
        if calendar is None or not calendar.allows(actor_id, Permission.VIEW):
            return replace(value, calendar=None)
    return value
