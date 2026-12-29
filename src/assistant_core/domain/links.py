from dataclasses import dataclass
from enum import StrEnum

from assistant_core.exceptions import InvalidLinkOperationError


class ObjectKind(StrEnum):
    TASK = "task"
    NOTE = "note"
    EVENT = "event"
    EVENT_SERIES = "event_series"
    FILE = "file"
    CALENDAR = "calendar"


@dataclass(frozen=True, order=True, slots=True)
class ObjectRef:
    """Stable identity within a namespace, ordered by scope, kind and ID."""

    scope_id: str
    kind: ObjectKind
    object_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ObjectKind):
            raise InvalidLinkOperationError("Object reference requires an ObjectKind")
        for value in (self.scope_id, self.object_id):
            if not isinstance(value, str) or not value.strip():
                raise InvalidLinkOperationError("Scope and object IDs must be non-blank strings")


_SUPPORTED_PAIRS = frozenset({
    frozenset({ObjectKind.TASK, ObjectKind.NOTE}),
    frozenset({ObjectKind.TASK, ObjectKind.EVENT}),
    frozenset({ObjectKind.NOTE, ObjectKind.EVENT}),
    frozenset({ObjectKind.TASK, ObjectKind.EVENT_SERIES}),
    frozenset({ObjectKind.NOTE, ObjectKind.EVENT_SERIES}),
})


@dataclass(frozen=True, slots=True)
class Link:
    """One undirected edge with canonically ordered endpoints."""

    left: ObjectRef
    right: ObjectRef

    def __post_init__(self) -> None:
        left, right = self.left, self.right
        if frozenset({left.kind, right.kind}) not in _SUPPORTED_PAIRS:
            raise InvalidLinkOperationError("Unsupported link pair")
        if right < left:
            object.__setattr__(self, "left", right)
            object.__setattr__(self, "right", left)


@dataclass(frozen=True, slots=True)
class LinkPage:
    items: tuple[ObjectRef, ...]
    next_cursor: ObjectRef | None = None
