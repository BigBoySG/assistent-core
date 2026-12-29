from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from assistant_core.domain.collaboration import AccessPolicy, Invitation, SharedTask
from assistant_core.domain.entities.task import Task
from assistant_core.domain.links import ObjectRef
from assistant_core.ports.link_repository import LinkRepository
from assistant_core.ports.groups import GrantedObjectRepository, GroupRepository, ObjectGrantRepository
from assistant_core.ports.object_resolver import ObjectResolver
from assistant_core.ports.shared_objects import LinkedAccessRepository, PersonalObjectPromotion, SharedObjectRepository


class AccountAccess(Protocol):
    def is_active(self, account_id: str) -> bool:
        """Whether the current account may use the planner."""
        ...


class SharedTaskRepository(Protocol):
    """Shared task snapshots are detached from repository state."""

    def get(self, ref: ObjectRef) -> SharedTask | None: ...
    def list_for(self, actor_id: str) -> Sequence[SharedTask]: ...
    def insert(self, task: SharedTask) -> None: ...
    def replace(self, task: SharedTask, *, expected_revision: int) -> None: ...
    def delete(self, ref: ObjectRef, *, expected_revision: int) -> None: ...


class CollaborationRepository(Protocol):
    """Membership and invitations. Deleting a policy removes its invitations."""

    def get_policy(self, ref: ObjectRef) -> AccessPolicy | None: ...
    def save_policy(self, policy: AccessPolicy) -> None: ...
    def delete_policy(self, ref: ObjectRef) -> None: ...
    def get_invitation(self, invitation_id: str) -> Invitation | None: ...
    def find_pending(self, ref: ObjectRef, recipient_id: str) -> Invitation | None: ...
    def invitations_for(self, recipient_id: str) -> Sequence[Invitation]: ...
    def save_invitation(self, invitation: Invitation) -> None: ...


@dataclass(frozen=True, slots=True)
class PersonalTaskSnapshot:
    task: Task
    revision: int


class TaskPromotionRepository(Protocol):
    def load_personal(self, actor_id: str, ref: ObjectRef) -> PersonalTaskSnapshot | None:
        """Resolve an owned personal task using current authorization."""
        ...

    def finish_promotion(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        """Compare revision, move private edges and routing, and remove personal data atomically."""
        ...


class PrivateLinkStore(Protocol):
    def repository_for(self, actor_id: str) -> LinkRepository: ...
    def personal_resolver_for(self, actor_id: str) -> ObjectResolver:
        """Resolve personal objects owned by this actor, including personal tasks."""
        ...

    def delete_for(self, ref: ObjectRef, *, actor_id: str | None = None) -> None:
        """Delete edges for one holder or all holders if actor_id is absent."""
        ...


@dataclass(frozen=True, slots=True)
class CollaborationSession:
    tasks: SharedTaskRepository
    collaboration: CollaborationRepository
    accounts: AccountAccess
    promotion: TaskPromotionRepository | None = None
    private_links: PrivateLinkStore | None = None
    groups: GroupRepository | None = None
    grants: ObjectGrantRepository | None = None
    granted_objects: GrantedObjectRepository | None = None
    objects: SharedObjectRepository | None = None
    object_promotion: PersonalObjectPromotion | None = None
    linked_access: LinkedAccessRepository | None = None


class CollaborationStore(Protocol):
    def transaction(self, *, write: bool = False) -> AbstractContextManager[CollaborationSession]:
        """Provide one consistent view of current account rights, policy and data.

        A write transaction must serialize authorization checks with mutations,
        including changes to account access, and roll back all changes on error.
        Task replace/delete must compare expected_revision within the same unit.
        """
        ...
