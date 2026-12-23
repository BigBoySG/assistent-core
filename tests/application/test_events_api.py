from datetime import date

from assistant_core import EventException, EventRecord, EventSchedule, Recurrence, UpcomingOptions, create_assistant_core


def test_upcoming_uses_shifted_series_and_exceptions_from_the_repository():
    segment = EventRecord(
        id=1, series_id=1, day=date(2026, 1, 1), first_day=date(2026, 1, 3),
        stop_day=None, day_offset=2, title="Series", start_time="10:00",
        end_time="11:00", description="", category_id=None,
        recurrence=Recurrence(frequency="daily", count=4),
    )
    moved = EventException(1, date(2026, 1, 3), date(2026, 1, 8), {
        "day": "2026-01-08", "title": "Moved",
    })
    cancelled = EventException(1, date(2026, 1, 4), None, None)

    class Repository:
        def load_schedule(self, start: date, end: date) -> EventSchedule:
            assert (start, end) == (date(2026, 1, 4), date(2026, 1, 8))
            return EventSchedule([], [segment], [(segment, moved), (segment, cancelled)])

    core = create_assistant_core(event_repository=Repository())
    assert core.events is not None
    options = UpcomingOptions(now="2026-01-04T10:00:00", days=4)
    events = core.events.upcoming(options)
    assert [event.day for event in events] == [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 8)]
    assert events[-1].occurrence_day == date(2026, 1, 3)
    assert events[-1].title == "Moved"
    assert core.events.upcoming(options.model_copy(update={"nearest": True})) == events[:1]
    assert core.events.schedule(date(2026, 1, 4), date(2026, 1, 8)) == events
