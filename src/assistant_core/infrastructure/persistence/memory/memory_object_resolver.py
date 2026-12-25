from collections.abc import Collection, Iterable

from assistant_core.domain.links import ObjectRef


class MemoryObjectResolver:
    """Resolve from an explicit set of currently visible object references."""

    def __init__(self, refs: Iterable[ObjectRef] = ()) -> None:
        self._refs = set(refs)

    def visible(self, refs: Collection[ObjectRef]) -> set[ObjectRef]:
        return self._refs.intersection(refs)
