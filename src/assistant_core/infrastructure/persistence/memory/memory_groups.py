from assistant_core.application.api.object_grants_api import check_group_revision
from assistant_core.domain.groups import Group, GroupInvitation, GroupMembership, GroupRole, ObjectGrant
from assistant_core.domain.links import ObjectRef
from assistant_core.exceptions import CollaborationNotFoundError, InvalidCollaborationOperationError


class MemoryGroupRepository:
    """Used only under the surrounding memory store transaction lock."""

    def __init__(self) -> None:
        self._groups: dict[str, Group] = {}
        self._members: dict[str, GroupMembership] = {}
        self._invitations: dict[str, GroupInvitation] = {}

    def get_group(self, group_id: str) -> Group | None:
        return self._groups.get(group_id)

    def groups_for(self, account_id: str) -> list[Group]:
        return [self._groups[item.group_id] for item in self._members.values() if item.account_id == account_id]

    def insert_group(self, group: Group) -> None:
        if group.id in self._groups:
            raise InvalidCollaborationOperationError("Group identity already exists")
        self._groups[group.id] = group

    def _check(self, group_id: str, expected_revision: int) -> None:
        group = self.get_group(group_id)
        if group is None:
            raise CollaborationNotFoundError("Group not found")
        check_group_revision(expected_revision, group.revision)

    def replace_group(self, group: Group, *, expected_revision: int) -> None:
        self._check(group.id, expected_revision)
        self._groups[group.id] = group

    def delete_group(self, group_id: str, *, expected_revision: int) -> None:
        self._check(group_id, expected_revision)
        del self._groups[group_id]
        self._members = {key: item for key, item in self._members.items() if item.group_id != group_id}
        self._invitations = {key: item for key, item in self._invitations.items() if item.group_id != group_id}

    def members_of(self, group_id: str) -> list[GroupMembership]:
        return [item for item in self._members.values() if item.group_id == group_id]

    def save_membership(self, membership: GroupMembership) -> None:
        if membership.group_id not in self._groups:
            raise CollaborationNotFoundError("Group not found")
        previous = self._members.get(membership.id)
        if previous is not None and (previous.group_id, previous.account_id) != (
            membership.group_id, membership.account_id,
        ):
            raise InvalidCollaborationOperationError("Membership identity cannot be reassigned")
        if any(item.id != membership.id and (item.account_id == membership.account_id
               or item.role == membership.role == GroupRole.OWNER) for item in self.members_of(membership.group_id)):
            raise InvalidCollaborationOperationError("Duplicate group participant or owner")
        self._members[membership.id] = membership

    def delete_membership(self, membership_id: str) -> None:
        del self._members[membership_id]

    def get_group_invitation(self, invitation_id: str) -> GroupInvitation | None:
        return self._invitations.get(invitation_id)

    def group_invitations(self, group_id: str) -> list[GroupInvitation]:
        return [item for item in self._invitations.values() if item.group_id == group_id]

    def group_invitations_for(self, account_id: str) -> list[GroupInvitation]:
        return [item for item in self._invitations.values() if item.recipient_id == account_id]

    def save_group_invitation(self, invitation: GroupInvitation) -> None:
        self._invitations[invitation.id] = invitation


class MemoryObjectGrantRepository:
    """Used only under the surrounding memory store transaction lock."""

    def __init__(self) -> None:
        self._grants: dict[tuple[ObjectRef, str], ObjectGrant] = {}

    def grants_for_object(self, ref: ObjectRef) -> list[ObjectGrant]:
        return [item for item in self._grants.values() if item.ref == ref]

    def grants_for_group(self, group_id: str) -> list[ObjectGrant]:
        return [item for item in self._grants.values() if item.group_id == group_id]

    def save_grant(self, grant: ObjectGrant) -> None:
        self._grants[grant.ref, grant.membership_id] = grant

    def delete_grant(self, ref: ObjectRef, membership_id: str) -> None:
        del self._grants[ref, membership_id]
