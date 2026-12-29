from dataclasses import replace
from datetime import date
from heapq import merge
from uuid import uuid4

from assistant_core.application.object_access import (
    calendar_roles, check_revision, reconcile_access, require_active, require_object, require_policy,
)
from assistant_core.application.shared_content import (
    delete_object, event_view, insert_object, object_repository, promote_object,
)
from assistant_core.domain.categories import validate_event_category
from assistant_core.domain.collaboration import Permission
from assistant_core.domain.event_changes import Scope
from assistant_core.domain.events import EventInput, EventSchedule, UpcomingOptions, event_order, schedule_events
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.schedule_changes import delete_from_schedule, new_schedule, update_schedule
from assistant_core.domain.shared_objects import CalendarAudience, SharedCalendar, SharedEvent, SharedOccurrence
from assistant_core.exceptions import (
    AccessPreviewConflictError, CollaborationNotFoundError, InvalidCollaborationOperationError,
)


_EVENT_KINDS = (ObjectKind.EVENT, ObjectKind.EVENT_SERIES)


class SharedEventsApi:
    def __init__(self, store, *, category_exists=None):
        self._store = store
        self._category_exists = category_exists or (lambda _: False)

    def create(self, actor_id: str, event: EventInput, *, scope_id: str) -> SharedEvent:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            validate_event_category(event.category_id, self._category_exists)
            schedule, next_id, _ = new_schedule(event)
            ref = ObjectRef(scope_id, ObjectKind.EVENT, str(uuid4()))
            return insert_object(session, actor_id, SharedEvent(ref, schedule, actor_id, next_segment_id=next_id))

    def get(self, actor_id: str, ref: ObjectRef) -> SharedEvent:
        with self._store.transaction() as session:
            require_policy(session, actor_id, ref, Permission.VIEW)
            return event_view(session, actor_id, require_object(session, ref, SharedEvent))

    def update(self, actor_id: str, ref: ObjectRef, segment_id: int, event: EventInput, *,
               expected_revision: int, occurrence_day: date | None = None,
               scope: Scope | None = None) -> SharedOccurrence:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.EDIT)
            current = require_object(session, ref, SharedEvent)
            check_revision(expected_revision, current.revision)
            if "category_id" in event.model_fields_set:
                validate_event_category(event.category_id, self._category_exists)
            schedule, next_id, result = update_schedule(
                current.schedule, current.next_segment_id, segment_id, event,
                occurrence_day=occurrence_day, scope=scope,
            )
            revision = current.revision
            if schedule != current.schedule:
                revision += 1
                updated = replace(current, schedule=schedule, next_segment_id=next_id, revision=revision)
                object_repository(session).replace_object(updated, expected_revision=expected_revision)
            return SharedOccurrence(ref, result, revision)

    def delete(self, actor_id: str, ref: ObjectRef, *, expected_revision: int, segment_id: int | None = None,
               occurrence_day: date | None = None, scope: Scope | None = None) -> None:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.DELETE)
            current = require_object(session, ref, SharedEvent)
            check_revision(expected_revision, current.revision)
            if segment_id is None:
                if scope is not None or occurrence_day is not None:
                    raise InvalidCollaborationOperationError("A segment is required for a scoped deletion")
                delete_object(session, ref, expected_revision)
                return
            schedule = delete_from_schedule(current.schedule, current.next_segment_id, segment_id,
                                            occurrence_day=occurrence_day, scope=scope)
            if not (schedule.standalone or schedule.segments):
                delete_object(session, ref, expected_revision)
            else:
                object_repository(session).replace_object(
                    replace(current, schedule=schedule, revision=current.revision + 1),
                    expected_revision=expected_revision,
                )

    def promote(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> SharedEvent:
        if ref.kind not in _EVENT_KINDS:
            raise CollaborationNotFoundError("Personal event not found")
        with self._store.transaction(write=True) as session:
            return promote_object(session, actor_id, ref, expected_revision)

    def schedule(self, actor_id: str, start: date, end: date, *,
                 calendar: ObjectRef | None = None) -> list[SharedOccurrence]:
        with self._store.transaction() as session:
            return list(self._occurrences(session, actor_id, start, end, calendar))

    def upcoming(self, actor_id: str, options: UpcomingOptions, *,
                 calendar: ObjectRef | None = None) -> list[SharedOccurrence]:
        with self._store.transaction() as session:
            result = []
            seen = set()
            for occurrence in self._occurrences(session, actor_id, options.now.date(), options.deadline().date(),
                                                calendar, options):
                if options.nearest and occurrence.event.series_id is not None:
                    key = (occurrence.ref, occurrence.event.series_id)
                    if key in seen:
                        continue
                    seen.add(key)
                result.append(occurrence)
                if len(result) == options.limit:
                    break
            return result

    @staticmethod
    def _occurrences(session, actor_id, start, end, calendar, options=None):
        require_active(session, actor_id)
        if start > end:
            raise InvalidCollaborationOperationError("Invalid schedule range")
        if calendar is not None:
            require_policy(session, actor_id, calendar, Permission.VIEW)
            require_object(session, calendar, SharedCalendar)
        streams = []
        for kind in _EVENT_KINDS:
            for value in object_repository(session).list_objects(kind):
                policy = session.collaboration.get_policy(value.ref)
                if policy is None or not policy.allows(actor_id, Permission.VIEW):
                    continue
                if calendar is None or value.calendar == calendar:
                    streams.append(_event_stream(value, start, end, options))
        return merge(*streams, key=lambda item: (*event_order(item.event), item.ref))

    def preview_calendar(self, actor_id: str, ref: ObjectRef, calendar: ObjectRef | None) -> CalendarAudience:
        with self._store.transaction() as session:
            return self._preview_calendar(session, actor_id, ref, calendar)

    def move_to_calendar(self, actor_id: str, confirmation: CalendarAudience) -> SharedEvent:
        with self._store.transaction(write=True) as session:
            current = self._preview_calendar(session, actor_id, confirmation.event, confirmation.calendar)
            check_revision(confirmation.event_revision, current.event_revision)
            if current != confirmation:
                raise AccessPreviewConflictError("Calendar audience changed")
            value = require_object(session, current.event, SharedEvent)
            if value.calendar == current.calendar:
                return value
            updated = replace(value, calendar=current.calendar, revision=value.revision + 1)
            object_repository(session).replace_object(updated, expected_revision=value.revision)
            reconcile_access(session, advanced=(value.ref,))
            return updated

    @staticmethod
    def _preview_calendar(session, actor_id, ref, calendar):
        policy = require_policy(session, actor_id, ref, Permission.MANAGE)
        event = require_object(session, ref, SharedEvent)
        target = None
        if calendar is not None:
            require_policy(session, actor_id, calendar, Permission.MANAGE)
            target = require_object(session, calendar, SharedCalendar)
        previous = None if event.calendar is None else require_object(session, event.calendar, SharedCalendar)
        after = policy.with_sources(calendar_roles=calendar_roles(session, calendar))
        active = session.accounts.is_active
        return CalendarAudience(
            ref, event.revision, event.calendar, calendar, target.revision if target else None,
            previous.revision if previous else None,
            tuple(item for item in policy.effective_members if active(item[0])),
            tuple(item for item in after.effective_members if active(item[0])),
        )


def _event_stream(value, start, end, options):
    schedule = value.schedule
    limited = EventSchedule(tuple(row for row in schedule.standalone if start <= row.day <= end),
                            schedule.segments, schedule.exceptions)
    for event in schedule_events(limited, start, end, options):
        yield SharedOccurrence(value.ref, event, value.revision)
