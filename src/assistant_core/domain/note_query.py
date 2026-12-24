from collections.abc import Iterable
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, StrictInt

from assistant_core.domain.entities.note import Note


class NoteSort(str, Enum):
    UPDATED_DESC = "updated_desc"
    UPDATED_ASC = "updated_asc"
    CREATED_DESC = "created_desc"
    CREATED_ASC = "created_asc"
    TITLE = "title"


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class NoteQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = ""
    category_ids: frozenset[StrictInt] | None = None
    include_uncategorized: bool = False
    sort: NoteSort = NoteSort.UPDATED_DESC

    def _matches_category(self, note: Note) -> bool:
        if self.category_ids is None and not self.include_uncategorized:
            return True
        if note.category_id is None:
            return self.include_uncategorized
        return self.category_ids is not None and note.category_id in self.category_ids

    def select(self, notes: Iterable[Note]) -> list[Note]:
        term = self.text.strip().casefold()
        selected = sorted((
            note for note in notes
            if self._matches_category(note) and (term in note.title.casefold() or term in note.body.casefold())
        ), key=lambda note: note.id)

        if self.sort == NoteSort.TITLE:
            selected.sort(key=lambda note: note.title.casefold())
        elif self.sort in (NoteSort.CREATED_ASC, NoteSort.CREATED_DESC):
            selected.sort(key=lambda note: _utc(note.created_at), reverse=self.sort == NoteSort.CREATED_DESC)
        else:
            selected.sort(key=lambda note: _utc(note.updated_at or note.created_at),
                          reverse=self.sort == NoteSort.UPDATED_DESC)
        selected.sort(key=lambda note: note.pinned, reverse=True)
        return selected
