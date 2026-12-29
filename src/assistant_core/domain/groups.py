from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from assistant_core.domain.collaboration import InvitationState, Role
from assistant_core.domain.links import ObjectRef
from assistant_core.exceptions import InvalidCollaborationOperationError


class GroupRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


def new_id() -> str:
    return str(uuid4())


def _validate_ids(*values: str) -> None:
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise InvalidCollaborationOperationError("IDs must be non-blank strings")


@dataclass(frozen=True, slots=True)
class Group:
    name: str
    description: str = ""
    id: str = field(default_factory=new_id)
    revision: int = 1

    def __post_init__(self) -> None:
        _validate_ids(self.id, self.name)
        if not isinstance(self.description, str) or type(self.revision) is not int or self.revision < 1:
            raise InvalidCollaborationOperationError("Invalid group")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "description", self.description.strip())


@dataclass(frozen=True, slots=True)
class GroupMembership:
    group_id: str
    account_id: str
    role: GroupRole = GroupRole.MEMBER
    id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        _validate_ids(self.group_id, self.account_id, self.id)
        if not isinstance(self.role, GroupRole):
            raise InvalidCollaborationOperationError("Invalid group role")


@dataclass(frozen=True, slots=True)
class GroupInvitation:
    group_id: str
    inviter_id: str
    recipient_id: str
    role: GroupRole
    expires_at: datetime
    id: str = field(default_factory=new_id)
    state: InvitationState = InvitationState.PENDING
    revision: int = 1

    def __post_init__(self) -> None:
        _validate_ids(self.group_id, self.inviter_id, self.recipient_id, self.id)
        if (self.inviter_id == self.recipient_id or self.role not in (GroupRole.ADMIN, GroupRole.MEMBER)
                or not isinstance(self.role, GroupRole) or not isinstance(self.state, InvitationState)
                or not isinstance(self.expires_at, datetime) or self.expires_at.utcoffset() is None
                or type(self.revision) is not int or self.revision < 1):
            raise InvalidCollaborationOperationError("Invalid group invitation")

    def close(self, state: InvitationState) -> "GroupInvitation":
        if self.state != InvitationState.PENDING or state == InvitationState.PENDING:
            raise InvalidCollaborationOperationError("Group invitation is closed")
        return replace(self, state=state, revision=self.revision + 1)

    def at(self, now: datetime) -> "GroupInvitation":
        if self.state == InvitationState.PENDING and now >= self.expires_at:
            return self.close(InvitationState.EXPIRED)
        return self


@dataclass(frozen=True, slots=True)
class GroupInvitationNotice:
    invitation: GroupInvitation
    group_name: str | None
    group_revision: int | None


@dataclass(frozen=True, slots=True)
class ObjectGrant:
    ref: ObjectRef
    group_id: str
    membership_id: str
    account_id: str
    role: Role

    def __post_init__(self) -> None:
        _validate_ids(self.group_id, self.membership_id, self.account_id)
        if not isinstance(self.ref, ObjectRef) or not isinstance(self.role, Role) or self.role == Role.OWNER:
            raise InvalidCollaborationOperationError("Group grants require editor or viewer role")
