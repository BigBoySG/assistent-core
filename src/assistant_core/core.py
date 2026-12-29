from assistant_core.application.api.collaboration_api import CollaborationApi
from assistant_core.application.api.events_api import EventsApi
from assistant_core.application.api.groups_api import GroupsApi
from assistant_core.application.api.links_api import LinksApi
from assistant_core.application.api.notes_api import NotesApi
from assistant_core.application.api.object_grants_api import ObjectGrantsApi
from assistant_core.application.api.shared_tasks_api import SharedTasksApi
from assistant_core.application.api.tasks_api import TasksApi


class AssistantCore:
    def __init__(
        self, tasks: TasksApi, *, events: EventsApi | None = None, notes: NotesApi | None = None,
        links: LinksApi | None = None,
        shared_tasks: SharedTasksApi | None = None, collaboration: CollaborationApi | None = None,
        groups: GroupsApi | None = None, object_grants: ObjectGrantsApi | None = None,
    ) -> None:
        self.tasks = tasks
        self.events = events
        self.notes = notes
        self.links = links
        self.shared_tasks = shared_tasks
        self.collaboration = collaboration
        self.groups = groups
        self.object_grants = object_grants
