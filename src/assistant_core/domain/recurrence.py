from datetime import date
from typing import Annotated, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Recurrence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frequency: Literal["daily", "weekly", "monthly", "yearly"]
    interval: Annotated[int, Field(strict=True, ge=1, le=999)] = 1
    weekdays: list[Annotated[int, Field(strict=True, ge=0, le=6)]] = Field(
        default_factory=list, max_length=7
    )
    until: date | None = None
    count: Annotated[int, Field(strict=True, ge=1, le=10000)] | None = None

    @model_validator(mode="after")
    def validate_rule(self):
        if self.until is not None and self.count is not None:
            raise ValueError("Укажите дату окончания или количество событий.")
        if self.weekdays and (
            self.frequency != "weekly" or len(self.weekdays) != len(set(self.weekdays))
        ):
            raise ValueError("Для еженедельного повтора выберите уникальные дни недели.")
        self.weekdays.sort()
        return self

    def days(self, anchor: date, start: date, end: date) -> Iterator[date]:
        start = max(start, anchor)
        end = min(end, self.until or date.max)
        if start > end:
            return
        if self.frequency in ("daily", "weekly"):
            yield from self.fixed_days(anchor, start, end)
        else:
            yield from self.calendar_days(anchor, start, end)

    def fixed_days(self, anchor: date, start: date, end: date) -> Iterator[date]:
        weekly = self.frequency == "weekly"
        origin = anchor.toordinal() - (anchor.weekday() if weekly else 0)
        step = self.interval * (7 if weekly else 1)
        offsets = (self.weekdays or [anchor.weekday()]) if weekly else [0]
        skipped = sum(origin + offset < anchor.toordinal() for offset in offsets)
        first = (start.toordinal() - origin) // step
        last = (end.toordinal() - origin) // step
        for period in range(first, last + 1):
            for index, offset in enumerate(offsets):
                position = period * len(offsets) + index - skipped
                if self.count is not None and position >= self.count:
                    return
                ordinal = origin + period * step + offset
                if start.toordinal() <= ordinal <= end.toordinal():
                    yield date.fromordinal(ordinal)

    def calendar_days(self, anchor: date, start: date, end: date) -> Iterator[date]:
        origin = anchor.year * 12 + anchor.month - 1
        step = self.interval * (12 if self.frequency == "yearly" else 1)
        first = (start.year * 12 + start.month - 1 - origin) // step
        last = (end.year * 12 + end.month - 1 - origin) // step
        position = 0
        # A finite rule counts valid calendar dates, including those before the query.
        for period in range(0 if self.count is not None else first, last + 1):
            year, month = divmod(origin + period * step, 12)
            try:
                day = date(year, month + 1, anchor.day)
            except ValueError:
                continue
            position += 1
            if self.count is not None and position > self.count:
                return
            if start <= day <= end:
                yield day
