from datetime import date
from typing import Protocol

from assistant_core.domain.events import EventSchedule


class EventScheduleRepository(Protocol):
    def load_schedule(self, start: date, end: date) -> EventSchedule:
        """Return a consistent snapshot for the inclusive date range.

        Include overlapping series segments and exceptions whose original
        or replacement date is in the range.
        """
        ...
