from assistant_core.domain.links import Link, LinkPage, ObjectKind, ObjectRef
from assistant_core.exceptions import InvalidLinkOperationError, LinkTargetNotFoundError
from assistant_core.ports.link_repository import LinkRepository
from assistant_core.ports.object_resolver import ObjectResolver


class LinksApi:
    """Manage links using the host's repository and object visibility context."""

    def __init__(self, repository: LinkRepository, resolver: ObjectResolver) -> None:
        self._repository = repository
        self._resolver = resolver

    def add(self, left: ObjectRef, right: ObjectRef) -> Link:
        """Ensure a link exists and return its canonical value."""
        link = Link(left, right)
        self._require_visible(link.left, link.right)
        self._repository.add(link)
        return link

    def remove(self, left: ObjectRef, right: ObjectRef) -> bool:
        """Return whether the link between two accessible endpoints existed."""
        link = Link(left, right)
        self._require_visible(link.left, link.right)
        return self._repository.remove(link)

    def list_for(
        self, ref: ObjectRef, *, kind: ObjectKind | None = None, limit: int = 50,
        cursor: ObjectRef | None = None,
    ) -> LinkPage:
        """Return a page of visible references from either endpoint."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidLinkOperationError("Link page size must be an integer from 1 to 100")
        if kind is not None and not isinstance(kind, ObjectKind):
            raise InvalidLinkOperationError("Link filter requires an ObjectKind")
        if cursor is not None and (
            not isinstance(cursor, ObjectRef) or (kind is not None and cursor.kind != kind)
        ):
            raise InvalidLinkOperationError("Invalid link cursor for this query")
        self._require_visible(ref)
        visible: list[ObjectRef] = []
        batch_size = limit + 1
        after = cursor
        while True:
            candidates = self._repository.list_neighbors(ref, kind=kind, after=after, limit=batch_size)
            if not candidates:
                break
            accessible = self._resolver.visible(candidates)
            visible.extend(neighbor for neighbor in candidates if neighbor in accessible)
            if len(visible) > limit:
                return LinkPage(tuple(visible[:limit]), next_cursor=visible[limit - 1])
            if len(candidates) < batch_size:
                break
            after = candidates[-1]
        return LinkPage(tuple(visible))

    def _require_visible(self, *refs: ObjectRef) -> None:
        if not set(refs) <= self._resolver.visible(refs):
            raise LinkTargetNotFoundError("Link target not found")
