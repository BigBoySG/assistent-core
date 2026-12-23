from datetime import date

from assistant_core.domain.events import Event, UpcomingOptions, schedule_events, upcoming_events
from assistant_core.ports.event_schedule_repository import EventScheduleRepository


class EventsApi:
    def __init__(self, repository: EventScheduleRepository) -> None:
        self._repository = repository

    def schedule(self, start: date, end: date) -> list[Event]:
        schedule = self._repository.load_schedule(start, end)
        return list(schedule_events(schedule, start, end))

    def upcoming(self, options: UpcomingOptions) -> list[Event]:
        start, end = options.now.date(), options.deadline().date()
        schedule = self._repository.load_schedule(start, end)
        return upcoming_events(schedule_events(schedule, start, end, options), options)
