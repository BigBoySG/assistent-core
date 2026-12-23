"""Rules for selecting, moving and changing events and series."""

from datetime import date
from typing import Literal

from assistant_core.domain.events import (
    EVENT_FIELDS, Event, EventException, EventInput, EventRecord, InvalidOperation,
    PlannerError, as_event, series_days, shift_day,
)


Scope = Literal["one", "following", "all"]


class NotFound(PlannerError):
    pass


def first_occurrence(row):
    if not row.recurrence:
        return as_event(row)
    day = next(series_days(row, date.min, date.max), None)
    if day is None:
        raise InvalidOperation("По этому правилу в серии нет событий.")
    return as_event(row, day)


def exception_values(event):
    fields = {"day", *EVENT_FIELDS}
    if "category_id" not in event.model_fields_set:
        fields.remove("category_id")
    return event.model_dump(mode="json", include=fields)


def series_changes(event, current):
    changes = {field: getattr(event, field) for field in EVENT_FIELDS
               if field in event.model_fields_set and getattr(event, field) != getattr(current, field)}
    if "start_time" in changes or "end_time" in changes:
        changes.update(start_time=event.start_time, end_time=event.end_time)
    return changes


def recurrence_changed(event: EventInput, current: Event) -> bool:
    return "recurrence" in event.model_fields_set and event.recurrence != current.recurrence


def validate_single_recurrence_change(event: EventInput, current: Event) -> None:
    if recurrence_changed(event, current):
        raise InvalidOperation("Измените правило для серии или последующих событий.")


def selected_event(row: EventRecord, occurrence_day: date | None, scope: Scope | None,
                   exception: EventException | None) -> Event:
    if not row.recurrence:
        if occurrence_day is not None or scope is not None:
            raise InvalidOperation("Область действия доступна только для серии.")
        return as_event(row)
    if occurrence_day is None or scope not in ("one", "following", "all"):
        raise InvalidOperation("Укажите дату события серии и область действия.")
    if next(series_days(row, occurrence_day, occurrence_day), None) is None:
        raise NotFound("Событие не найдено.")
    if exception and exception.replacement is None:
        raise NotFound("Событие не найдено.")
    return as_event(row, occurrence_day, exception.replacement if exception else None)


def shifted_bounds(row, delta):
    first = shift_day(row.first_day, delta)
    stop = shift_day(row.stop_day, delta) if row.stop_day else None
    rule = row.recurrence
    if delta > 0 and stop is None and rule.count is not None:
        overflow_start = date.fromordinal(date.max.toordinal() - delta + 1)
        if next(series_days(row, overflow_start, date.max), None) is not None:
            raise InvalidOperation("Перенос выходит за пределы допустимых дат.")
    # Validate a shifted end date even for segments with no active occurrences.
    if rule.until:
        shift_day(rule.until, row.day_offset + delta)
    return first, stop


def validate_following_move(segments, boundary, new_boundary, occurrence_day):
    for previous in segments:
        if previous.first_day >= boundary:
            break
        if previous.first_day >= new_boundary or next(
            series_days(previous, new_boundary, date.fromordinal(occurrence_day.toordinal() - 1)),
            None,
        ) is not None:
            raise InvalidOperation("Новая дата пересекается с предыдущими событиями серии.")


def changed_exceptions(row, exceptions, changes, delta):
    for exception in exceptions:
        day = shift_day(exception.occurrence_day, delta)
        if next(series_days(row, day, day), None) is None:
            continue
        values = None
        if exception.replacement is not None:
            event = EventInput(**(exception.replacement | changes))
            event.day = shift_day(event.day, delta)
            values = exception_values(event)
        yield day, values
