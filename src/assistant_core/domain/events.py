"""Shared event records and chronological expansion of a schedule."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from heapq import merge
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from assistant_core.domain.recurrence import Recurrence


ClockTime = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


class EventInput(BaseModel):
    day: date
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    start_time: ClockTime
    end_time: ClockTime
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    category_id: int | None = None
    recurrence: Recurrence | None = None

    @model_validator(mode="after")
    def check_time_order(self):
        if self.end_time <= self.start_time:
            raise ValueError("Окончание должно быть позже начала.")
        return self


class Event(EventInput):
    id: int
    series_id: int | None = None
    occurrence_day: date | None = None


EVENT_FIELDS = ("title", "start_time", "end_time", "description", "category_id")


@dataclass(frozen=True)
class EventRecord:
    """An event or a segment of a recurring series before expansion."""

    id: int
    day: date
    title: str
    start_time: str
    end_time: str
    description: str
    category_id: int | None
    recurrence: Recurrence | None
    series_id: int | None
    first_day: date | None
    stop_day: date | None
    day_offset: int

    def event_fields(self):
        return {field: getattr(self, field) for field in EVENT_FIELDS}


@dataclass(frozen=True)
class EventException:
    event_id: int
    occurrence_day: date
    actual_day: date | None
    replacement: dict | None


@dataclass(frozen=True)
class EventSchedule:
    standalone: Sequence[EventRecord]
    segments: Sequence[EventRecord]
    exceptions: Sequence[tuple[EventRecord, EventException]]


class PlannerError(Exception):
    """The operation could not be completed."""


class InvalidOperation(PlannerError):
    pass


def series_days(row: EventRecord, start: date, end: date):
    anchor = row.day
    first = row.first_day
    if row.stop_day:
        stop = row.stop_day
        if stop <= start:
            return
        end = min(end, stop - timedelta(days=1))
    rule = row.recurrence
    offset = row.day_offset
    first_ordinal = max(1, max(start, first).toordinal() - offset)
    last_ordinal = min(date.max.toordinal(), end.toordinal() - offset)
    if first_ordinal <= last_ordinal:
        for day in rule.days(anchor, date.fromordinal(first_ordinal), date.fromordinal(last_ordinal)):
            yield date.fromordinal(day.toordinal() + offset)


def shift_day(day, delta):
    try:
        return day + timedelta(days=delta)
    except OverflowError as error:
        raise InvalidOperation("Перенос выходит за пределы допустимых дат.") from error


def as_event(row: EventRecord, occurrence: date | None = None, replacement: dict | None = None) -> Event:
    values = row.event_fields()
    values["day"] = occurrence or row.day
    if replacement:
        values.update(replacement)
    rule = row.recurrence.model_copy() if row.recurrence else None
    if rule:
        if rule.until:
            rule.until = shift_day(rule.until, row.day_offset)
        if rule.weekdays:
            rule.weekdays = sorted((weekday + row.day_offset) % 7 for weekday in rule.weekdays)
    return Event(
        id=row.id, series_id=row.series_id, occurrence_day=occurrence,
        recurrence=rule,
        **values,
    )


class UpcomingOptions(BaseModel):
    now: datetime
    days: Annotated[int, Field(gt=0)] = 30
    limit: Annotated[int, Field(gt=0)] = 5
    category_mode: Literal["all", "selected"] = "all"
    category_ids: frozenset[int] = frozenset()
    include_uncategorized: bool = False
    nearest: bool = False

    @model_validator(mode="after")
    def check_local_time(self):
        if self.now.utcoffset() is not None:
            raise ValueError("Укажите местное время без часового пояса.")
        return self

    def deadline(self):
        remaining = (date.max - self.now.date()).days
        if self.days > remaining:
            return datetime.max
        return self.now + timedelta(days=self.days)

    def includes_category(self, category_id):
        if self.category_mode == "all":
            return True
        if category_id is None:
            return self.include_uncategorized
        return category_id in self.category_ids


def event_order(event):
    return event.day, event.start_time, event.id, event.occurrence_day or event.day


def starts_between(event, start, end):
    starts = datetime.combine(event.day, time.fromisoformat(event.start_time))
    return start <= starts <= end


def occurrences(row, start, end, skipped, options, deadline):
    if options and not options.includes_category(row.category_id):
        return
    for day in series_days(row, start, end):
        if (row.id, day) in skipped:
            continue
        event = as_event(row, day)
        if options and not starts_between(event, options.now, deadline):
            continue
        yield event
        # A later occurrence in this segment cannot be the nearest in its series.
        if options and options.nearest:
            return


def schedule_events(schedule: EventSchedule, start: date, end: date,
                    options: UpcomingOptions | None = None) -> Iterator[Event]:
    """Expand ordinary occurrences and replacements in chronological order."""
    skipped = {(item.event_id, item.occurrence_day) for _, item in schedule.exceptions}
    fixed = [as_event(row) for row in schedule.standalone]
    fixed.extend(
        as_event(row, item.occurrence_day, item.replacement)
        for row, item in schedule.exceptions
        if item.actual_day and start <= item.actual_day <= end
    )
    deadline = options.deadline() if options else None
    if options:
        fixed = [
            event for event in fixed
            if options.includes_category(event.category_id) and starts_between(event, options.now, deadline)
        ]
    streams = (occurrences(row, start, end, skipped, options, deadline) for row in schedule.segments)
    return merge(sorted(fixed, key=event_order), *streams, key=event_order)


def upcoming_events(events: Iterator[Event], options: UpcomingOptions) -> list[Event]:
    if options.nearest:
        events = nearest_per_series(events)
    result = []
    for event in events:
        result.append(event)
        if len(result) == options.limit:
            break
    return result


def nearest_per_series(events):
    seen = set()
    for event in events:
        if event.series_id is not None:
            if event.series_id in seen:
                continue
            seen.add(event.series_id)
        yield event
