from collections.abc import Collection, Set
from typing import Protocol

from assistant_core.domain.links import ObjectRef


class ObjectResolver(Protocol):
    """Resolve references in the host's current access context."""

    def visible(self, refs: Collection[ObjectRef]) -> Set[ObjectRef]:
        """Return the subset of requested references that exist and can be read."""
        ...
