from collections.abc import Callable

from assistant_core.application.api.collaboration_api import CollaborationApi
from assistant_core.application.api.events_api import EventsApi
from assistant_core.application.api.groups_api import GroupsApi
from assistant_core.application.api.linked_access_api import LinkedAccessApi
from assistant_core.application.api.links_api import LinksApi
from assistant_core.application.api.notes_api import NotesApi
from assistant_core.application.api.object_grants_api import ObjectGrantsApi
from assistant_core.application.api.shared_tasks_api import SharedTasksApi
from assistant_core.application.api.shared_calendars_api import SharedCalendarsApi
from assistant_core.application.api.shared_events_api import SharedEventsApi
from assistant_core.application.api.shared_notes_api import SharedNotesApi
from assistant_core.application.api.tasks_api import TasksApi
from assistant_core.application.services.task_service import TaskService
from assistant_core.core import AssistantCore
from assistant_core.infrastructure.persistence.memory.memory_note_repository import MemoryNoteRepository
from assistant_core.infrastructure.persistence.memory.memory_task_repository import (
    MemoryTaskRepository,
)
from assistant_core.ports.collaboration import CollaborationStore
from assistant_core.ports.event_schedule_repository import EventScheduleRepository
from assistant_core.ports.link_repository import LinkRepository
from assistant_core.ports.note_repository import NoteRepository
from assistant_core.ports.object_resolver import ObjectResolver
from assistant_core.ports.task_repository import TaskRepository


def create_assistant_core(
    *,
    task_repository: TaskRepository | None = None,
    event_repository: EventScheduleRepository | None = None,
    category_exists: Callable[[int], bool] | None = None,
    note_repository: NoteRepository | None = None,
    link_repository: LinkRepository | None = None,
    object_resolver: ObjectResolver | None = None,
    collaboration_store: CollaborationStore | None = None,
    shared_category_exists: Callable[[int], bool] | None = None,
) -> AssistantCore:
    if (link_repository is None) != (object_resolver is None):
        raise ValueError("Link repository and object resolver must be configured together")
    links_api = None
    if link_repository is not None and object_resolver is not None:
        links_api = LinksApi(link_repository, object_resolver)
    if task_repository is None:
        task_repository = MemoryTaskRepository()
    task_service = TaskService(task_repository=task_repository, category_exists=category_exists)
    task_api = TasksApi(task_service=task_service)
    event_api = EventsApi(event_repository) if event_repository is not None else None
    if note_repository is None:
        note_repository = MemoryNoteRepository()
    notes_api = NotesApi(note_repository, category_exists=category_exists)
    shared_tasks = collaboration = groups = object_grants = None
    shared_notes = shared_events = shared_calendars = linked_access = None
    if collaboration_store is not None:
        shared_tasks = SharedTasksApi(collaboration_store, category_exists=shared_category_exists)
        collaboration = CollaborationApi(collaboration_store)
        groups = GroupsApi(collaboration_store)
        object_grants = ObjectGrantsApi(collaboration_store)
        shared_notes = SharedNotesApi(collaboration_store, category_exists=shared_category_exists)
        shared_events = SharedEventsApi(collaboration_store, category_exists=shared_category_exists)
        shared_calendars = SharedCalendarsApi(collaboration_store)
        linked_access = LinkedAccessApi(collaboration_store)
    return AssistantCore(tasks=task_api, events=event_api, notes=notes_api, links=links_api,
                         shared_tasks=shared_tasks, collaboration=collaboration,
                         groups=groups, object_grants=object_grants, shared_notes=shared_notes,
                         shared_events=shared_events, shared_calendars=shared_calendars, linked_access=linked_access)
