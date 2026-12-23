from assistant_core.application.api.events_api import EventsApi
from assistant_core.application.api.tasks_api import TasksApi


class AssistantCore:
    def __init__(self, tasks: TasksApi, *, events: EventsApi | None = None) -> None:
        self.tasks = tasks
        self.events = events
