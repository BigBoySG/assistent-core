from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from assistant_core.domain.entities.task import Task
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.exceptions import InvalidCollaborationOperationError


class Role(StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class Permission(StrEnum):
    VIEW = "view"
    EDIT = "edit"
    MANAGE = "manage"
    DELETE = "delete"
    PRIVATE_LINKS = "private_links"


_PERMISSIONS = {
    Role.OWNER: frozenset(Permission),
    Role.EDITOR: frozenset({Permission.VIEW, Permission.EDIT, Permission.PRIVATE_LINKS}),
    Role.VIEWER: frozenset({Permission.VIEW, Permission.PRIVATE_LINKS}),
}
_ROLE_ORDER = {None: 0, Role.VIEWER: 1, Role.EDITOR: 2, Role.OWNER: 3}


def strongest_role(left: Role | None, right: Role | None) -> Role | None:
    return left if _ROLE_ORDER[left] >= _ROLE_ORDER[right] else right


def weakest_role(left: Role | None, right: Role | None) -> Role | None:
    return right if _ROLE_ORDER[left] >= _ROLE_ORDER[right] else left


class InvitationState(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class Assignment:
    account_id: str


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    ref: ObjectRef
    owner_id: str
    members: tuple[tuple[str, Role], ...] = ()
    assignments: frozenset[Assignment] = frozenset()
    group_roles: tuple[tuple[str, Role], ...] = ()
    calendar_roles: tuple[tuple[str, Role], ...] = ()
    linked_roles: tuple[tuple[str, Role], ...] = ()

    def __post_init__(self) -> None:
        roles = dict(self.members)
        sources = (self.group_roles, self.calendar_roles, self.linked_roles)
        if (not self.owner_id or self.owner_id in roles or len(roles) != len(self.members)
                or any(len(dict(source)) != len(source) for source in sources)
                or any(not account or not isinstance(role, Role) or role == Role.OWNER
                       for source in (self.members, *sources) for account, role in source)):
            raise InvalidCollaborationOperationError("Access policy requires exactly one owner and unique members")
        if any(self.role_of(item.account_id) is None for item in self.assignments):
            raise InvalidCollaborationOperationError("Assignees must be accepted participants")
        object.__setattr__(self, "members", tuple(sorted(roles.items())))
        for name in ("group_roles", "calendar_roles", "linked_roles"):
            object.__setattr__(self, name, tuple(sorted(getattr(self, name))))
        object.__setattr__(self, "assignments", frozenset(self.assignments))

    def role_of(self, actor_id: str) -> Role | None:
        return strongest_role(self.base_role_of(actor_id), dict(self.linked_roles).get(actor_id))

    def base_role_of(self, actor_id: str, *, include_calendar: bool = True) -> Role | None:
        role = strongest_role(self.direct_role_of(actor_id), dict(self.group_roles).get(actor_id))
        if include_calendar:
            role = strongest_role(role, dict(self.calendar_roles).get(actor_id))
        return role

    def direct_role_of(self, actor_id: str) -> Role | None:
        if actor_id == self.owner_id:
            return Role.OWNER
        return dict(self.members).get(actor_id)

    @property
    def effective_members(self) -> tuple[tuple[str, Role], ...]:
        roles = dict(self.members)
        for source in (self.group_roles, self.calendar_roles, self.linked_roles):
            for account, role in source:
                if account != self.owner_id:
                    roles[account] = strongest_role(role, roles.get(account))
        return tuple(sorted(roles.items()))

    def with_group_roles(self, roles: tuple[tuple[str, Role], ...]) -> "AccessPolicy":
        return self.with_sources(group_roles=roles)

    def with_sources(self, **sources) -> "AccessPolicy":
        participants = {self.owner_id}
        for name in ("members", "group_roles", "calendar_roles", "linked_roles"):
            participants.update(dict(sources.get(name, getattr(self, name))))
        return replace(self, **sources, assignments=frozenset(
            item for item in self.assignments if item.account_id in participants))

    def allows(self, actor_id: str, permission: Permission) -> bool:
        return permission in _PERMISSIONS.get(self.role_of(actor_id), ())

    def with_role(self, account_id: str, role: Role) -> "AccessPolicy":
        roles = dict(self.members)
        roles[account_id] = role
        return replace(self, members=tuple(sorted(roles.items())))

    def without_member(self, account_id: str) -> "AccessPolicy":
        if account_id == self.owner_id:
            raise InvalidCollaborationOperationError("Transfer ownership before leaving")
        return self.with_sources(
            members=tuple(item for item in self.members if item[0] != account_id),
            group_roles=tuple(item for item in self.group_roles if item[0] != account_id),
            linked_roles=tuple(item for item in self.linked_roles if item[0] != account_id),
        )

    def transfer_to(self, account_id: str) -> "AccessPolicy":
        roles = dict(self.members)
        if account_id == self.owner_id or self.role_of(account_id) is None:
            raise InvalidCollaborationOperationError("New owner must be an accepted participant")
        roles.pop(account_id, None)
        roles[self.owner_id] = Role.EDITOR
        return replace(self, owner_id=account_id, members=tuple(sorted(roles.items())))


@dataclass(frozen=True, slots=True)
class SharedTask:
    ref: ObjectRef
    task: Task
    created_by: str
    revision: int = 1
    promoted: bool = False

    def __post_init__(self) -> None:
        if (self.ref.kind != ObjectKind.TASK or self.ref.object_id != self.task.id
                or not self.created_by or type(self.revision) is not int or self.revision < 1):
            raise InvalidCollaborationOperationError("Invalid shared task identity or revision")


@dataclass(frozen=True, slots=True)
class Invitation:
    ref: ObjectRef
    inviter_id: str
    recipient_id: str
    role: Role
    expires_at: datetime
    id: str = field(default_factory=lambda: str(uuid4()))
    state: InvitationState = InvitationState.PENDING
    revision: int = 1

    def __post_init__(self) -> None:
        if (not self.inviter_id or not self.recipient_id or self.inviter_id == self.recipient_id
                or not isinstance(self.role, Role) or self.role == Role.OWNER
                or not isinstance(self.state, InvitationState) or self.expires_at.utcoffset() is None
                or type(self.revision) is not int or self.revision < 1):
            raise InvalidCollaborationOperationError("Invalid invitation")

    def close(self, state: InvitationState) -> "Invitation":
        if self.state != InvitationState.PENDING or state == InvitationState.PENDING:
            raise InvalidCollaborationOperationError("Invitation cannot transition")
        return replace(self, state=state, revision=self.revision + 1)

    def at(self, now: datetime) -> "Invitation":
        if self.state == InvitationState.PENDING and now >= self.expires_at:
            return self.close(InvitationState.EXPIRED)
        return self


@dataclass(frozen=True, slots=True)
class InvitationNotice:
    id: str
    inviter_id: str
    role: Role
    expires_at: datetime
    state: InvitationState
    revision: int

    @classmethod
    def from_invitation(cls, invitation: Invitation) -> "InvitationNotice":
        return cls(invitation.id, invitation.inviter_id, invitation.role, invitation.expires_at, invitation.state,
                   invitation.revision)
