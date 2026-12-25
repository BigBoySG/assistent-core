from threading import Lock

from assistant_core.domain.links import Link, ObjectKind, ObjectRef


class MemoryLinkRepository:
    """In-memory collection with one canonical value per link."""

    def __init__(self) -> None:
        self._links: set[Link] = set()
        self._lock = Lock()

    def add(self, link: Link) -> None:
        with self._lock:
            self._links.add(link)

    def remove(self, link: Link) -> bool:
        with self._lock:
            try:
                self._links.remove(link)
            except KeyError:
                return False
            return True

    def list_neighbors(
        self, ref: ObjectRef, *, kind: ObjectKind | None, after: ObjectRef | None, limit: int,
    ) -> list[ObjectRef]:
        with self._lock:
            neighbors = [link.right for link in self._links if link.left == ref]
            neighbors.extend(link.left for link in self._links if link.right == ref)
        return sorted(
            neighbor for neighbor in neighbors
            if (kind is None or neighbor.kind == kind) and (after is None or neighbor > after)
        )[:limit]

    def delete_for(self, ref: ObjectRef) -> None:
        with self._lock:
            self._links = {link for link in self._links if ref not in (link.left, link.right)}

    def snapshot(self) -> frozenset[Link]:
        with self._lock:
            return frozenset(self._links)
