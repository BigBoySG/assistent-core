"""Change an event snapshot without assigning storage or access responsibilities."""

from dataclasses import replace
from datetime import date

from assistant_core.domain.event_changes import (
    NotFound, Scope, changed_exceptions, exception_values, first_occurrence,
    recurrence_changed, selected_event, series_changes, shifted_bounds,
    validate_following_move, validate_single_recurrence_change,
)
from assistant_core.domain.events import Event, EventException, EventInput, EventRecord, EventSchedule, as_event, shift_day


class _ScheduleDraft:
    def __init__(self, schedule: EventSchedule, next_id: int) -> None:
        self.records = {row.id: row for row in (*schedule.standalone, *schedule.segments)}
        self.overrides = {(item.event_id, item.occurrence_day): item for _, item in schedule.exceptions}
        self.next_id = max(next_id, max(self.records, default=0) + 1)

    def snapshot(self) -> EventSchedule:
        rows = [self.records[key] for key in sorted(self.records)]
        return EventSchedule(
            tuple(row for row in rows if row.series_id is None),
            tuple(row for row in rows if row.series_id is not None),
            tuple((self.records[key[0]], self.overrides[key]) for key in sorted(self.overrides)),
        )

    def insert(self, event: EventInput, *, key=None, series_id=None, first_day=None,
               stop_day=None, day_offset=0) -> EventRecord:
        if key is None:
            key = self.next_id
            self.next_id += 1
        row = EventRecord(
            id=key, day=event.day, title=event.title, description=event.description,
            start_time=event.start_time, end_time=event.end_time, category_id=event.category_id,
            recurrence=event.recurrence, series_id=(series_id or key) if event.recurrence else None,
            first_day=(first_day or event.day) if event.recurrence else None,
            stop_day=stop_day, day_offset=day_offset,
        )
        self.records[key] = row
        return row

    def select(self, event_id, occurrence_day, scope):
        row = self.records.get(event_id)
        if row is None:
            raise NotFound("Event occurrence not found")
        exception = self.overrides.get((event_id, occurrence_day))
        return row, selected_event(row, occurrence_day, scope, exception)

    def series(self, series_id):
        return sorted((row for row in self.records.values() if row.series_id == series_id),
                      key=lambda row: (row.first_day, row.id))

    def exceptions(self, event_id, boundary=date.min):
        return [item for (key, day), item in self.overrides.items() if key == event_id and day >= boundary]

    def save_exception(self, event_id, occurrence_day, values):
        actual = date.fromisoformat(values["day"]) if values is not None else None
        self.overrides[event_id, occurrence_day] = EventException(event_id, occurrence_day, actual, values)

    def remove_exceptions(self, event_id, boundary=date.min):
        for item in self.exceptions(event_id, boundary):
            del self.overrides[event_id, item.occurrence_day]

    def remove(self, event_id):
        del self.records[event_id]
        self.remove_exceptions(event_id)

    def trim(self, series_id, boundary):
        for row in self.series(series_id):
            if row.first_day >= boundary:
                self.remove(row.id)
            elif row.stop_day is None or row.stop_day > boundary:
                self.records[row.id] = replace(row, stop_day=boundary)
                self.remove_exceptions(row.id, boundary)

    def shorten(self, series_id, boundary, new_boundary):
        for row in self.series(series_id):
            if row.first_day < boundary and row.stop_day is not None and row.stop_day > new_boundary:
                self.records[row.id] = replace(row, stop_day=new_boundary)
                self.remove_exceptions(row.id, new_boundary)

    def apply_exceptions(self, row, exceptions, changes, delta):
        for day, values in changed_exceptions(row, exceptions, changes, delta):
            self.save_exception(row.id, day, values)


def new_schedule(event: EventInput) -> tuple[EventSchedule, int, Event]:
    draft = _ScheduleDraft(EventSchedule((), (), ()), 1)
    result = first_occurrence(draft.insert(event))
    return draft.snapshot(), draft.next_id, result


def update_schedule(schedule: EventSchedule, next_id: int, segment_id: int, event: EventInput, *,
                    occurrence_day: date | None = None, scope: Scope | None = None
                    ) -> tuple[EventSchedule, int, Event]:
    draft = _ScheduleDraft(schedule, next_id)
    row, current = draft.select(segment_id, occurrence_day, scope)
    if "description" not in event.model_fields_set:
        event = event.model_copy(update={"description": current.description})
    if row.recurrence is None:
        if "category_id" not in event.model_fields_set:
            event = event.model_copy(update={"category_id": current.category_id})
        result = first_occurrence(draft.insert(event, key=row.id))
    else:
        result = _update_series(draft, row, event, current, scope)
    return draft.snapshot(), draft.next_id, result


def _update_series(draft, row, event, current, scope):
    key = current.occurrence_day
    if scope == "one":
        validate_single_recurrence_change(event, current)
        override = draft.overrides.get((row.id, key))
        if "category_id" not in event.model_fields_set and override and "category_id" in override.replacement:
            event = event.model_copy(update={"category_id": current.category_id})
        values = exception_values(event)
        draft.save_exception(row.id, key, values)
        return as_event(row, key, values)

    segments = draft.series(row.series_id)
    base = segments[0] if scope == "all" else row
    boundary = base.first_day if scope == "all" else key
    delta = (event.day - current.day).days
    new_boundary = shift_day(boundary, delta)
    moves_back = scope == "following" and delta < 0
    if moves_back:
        validate_following_move(segments, boundary, new_boundary, key)
    changes = series_changes(event, current)
    if recurrence_changed(event, current):
        exceptions = [item for segment in segments for item in draft.exceptions(segment.id, boundary)]
        draft.trim(row.series_id, boundary)
        updated = draft.insert(EventInput(
            day=new_boundary if event.recurrence else event.day, recurrence=event.recurrence,
            **(base.event_fields() | changes),
        ), series_id=row.series_id)
        if event.recurrence:
            draft.apply_exceptions(updated, exceptions, changes, delta)
        if moves_back:
            draft.shorten(row.series_id, boundary, new_boundary)
        return first_occurrence(updated)

    result_id = row.id
    if scope == "following" and row.first_day < boundary and (changes or delta):
        base_event = EventInput(day=row.day, recurrence=row.recurrence, **row.event_fields())
        updated = draft.insert(base_event, series_id=row.series_id, first_day=boundary,
                               stop_day=row.stop_day, day_offset=row.day_offset)
        draft.records[row.id] = replace(row, stop_day=boundary)
        for item in draft.exceptions(row.id, boundary):
            draft.save_exception(updated.id, item.occurrence_day, item.replacement)
        draft.remove_exceptions(row.id, boundary)
        segments.append(updated)
        result_id = updated.id
    if moves_back:
        draft.shorten(row.series_id, boundary, new_boundary)
    if changes or delta:
        for segment in segments:
            if segment.first_day < boundary:
                continue
            updated = replace(segment, **changes)
            exceptions = draft.exceptions(segment.id)
            if delta:
                first, stop = shifted_bounds(segment, delta)
                updated = replace(updated, first_day=first, stop_day=stop, day_offset=segment.day_offset + delta)
                draft.remove_exceptions(segment.id)
            draft.records[segment.id] = updated
            draft.apply_exceptions(updated, exceptions, changes, delta)
    return draft.select(result_id, shift_day(key, delta), scope)[1]


def delete_from_schedule(schedule: EventSchedule, next_id: int, segment_id: int, *,
                         occurrence_day: date | None = None, scope: Scope | None = None) -> EventSchedule:
    draft = _ScheduleDraft(schedule, next_id)
    row, _ = draft.select(segment_id, occurrence_day, scope)
    if row.series_id is None:
        draft.remove(row.id)
    elif scope == "one":
        draft.save_exception(row.id, occurrence_day, None)
    elif scope == "following":
        draft.trim(row.series_id, occurrence_day)
    else:
        for segment in draft.series(row.series_id):
            draft.remove(segment.id)
    return draft.snapshot()
