from collections.abc import Sequence
from typing import Protocol

from assistant_core.domain.links import Link, ObjectKind, ObjectRef


class LinkRepository(Protocol):
    """Store links within a collection authorized by the host for the operation."""

    def add(self, link: Link) -> None:
        """Atomically ensure the canonical link exists exactly once."""
        ...

    def remove(self, link: Link) -> bool:
        """Remove the canonical link and report whether it existed."""
        ...

    def list_neighbors(
        self, ref: ObjectRef, *, kind: ObjectKind | None, after: ObjectRef | None, limit: int,
    ) -> Sequence[ObjectRef]:
        """Read both directions in ObjectRef order, strictly after the cursor.

        Return up to limit distinct references. Apply the kind filter first.
        A short batch means the repository has no further matching references.
        """
        ...

    def delete_for(self, ref: ObjectRef) -> None:
        """Remove incident links during trusted object deletion, even after it disappears."""
        ...
