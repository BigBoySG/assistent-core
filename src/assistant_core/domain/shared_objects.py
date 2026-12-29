from dataclasses import dataclass

from assistant_core.domain.collaboration import Role
from assistant_core.domain.entities.note import Note
from assistant_core.domain.events import Event, EventSchedule
from assistant_core.domain.links import ObjectRef


@dataclass(frozen=True, slots=True)
class SharedNote:
    ref: ObjectRef
    note: Note
    created_by: str

    @property
    def revision(self) -> int:
        return self.note.revision


@dataclass(frozen=True, slots=True)
class SharedEvent:
    ref: ObjectRef
    schedule: EventSchedule
    created_by: str
    revision: int = 1
    calendar: ObjectRef | None = None
    next_segment_id: int = 1


@dataclass(frozen=True, slots=True)
class SharedOccurrence:
    ref: ObjectRef
    event: Event
    revision: int


@dataclass(frozen=True, slots=True)
class SharedCalendar:
    ref: ObjectRef
    name: str
    created_by: str
    revision: int = 1


SharedObject = SharedNote | SharedEvent | SharedCalendar


@dataclass(frozen=True, slots=True)
class CalendarAudience:
    event: ObjectRef
    event_revision: int
    previous_calendar: ObjectRef | None
    calendar: ObjectRef | None
    calendar_revision: int | None
    previous_calendar_revision: int | None
    before: tuple[tuple[str, Role], ...]
    after: tuple[tuple[str, Role], ...]


@dataclass(frozen=True, slots=True)
class LinkedAccessRule:
    source: ObjectRef
    target: ObjectRef
    approved_by: str
    recipients: tuple[tuple[str, Role], ...]
    include_calendar: bool = False
    revision: int = 1


@dataclass(frozen=True, slots=True)
class LinkedAccessTarget:
    ref: ObjectRef
    revision: int
    personal: bool
    recipients: tuple[tuple[str, Role], ...]
    title: str = ""
    effective_before: tuple[tuple[str, Role], ...] = ()
    effective_after: tuple[tuple[str, Role], ...] = ()


@dataclass(frozen=True, slots=True)
class LinkedAccessPreview:
    source: ObjectRef
    source_revision: int
    targets: tuple[LinkedAccessTarget, ...]
    role: Role
    all_targets: bool
    include_calendar: bool = False
