from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from assistant_core.application.api.object_grants_api import (
    check_group_revision as _check_revision, group_ports, remove_group_grants, require_group,
)
from assistant_core.application.api.shared_tasks_api import require_active
from assistant_core.domain.collaboration import InvitationState
from assistant_core.domain.groups import Group, GroupInvitation, GroupInvitationNotice, GroupMembership, GroupRole
from assistant_core.exceptions import (
    CollaborationForbiddenError, CollaborationNotFoundError,
    InvalidCollaborationOperationError,
)
from assistant_core.ports.collaboration import CollaborationSession, CollaborationStore
from assistant_core.ports.groups import GroupRepository


_MANAGERS = (GroupRole.OWNER, GroupRole.ADMIN)


def _membership(session: CollaborationSession, group_id: str, account_id: str) -> GroupMembership | None:
    groups, _ = group_ports(session)
    return next((member for member in groups.members_of(group_id) if member.account_id == account_id), None)


def _require_member(session: CollaborationSession, group_id: str, actor: str,
                    roles: tuple[GroupRole, ...] = tuple(GroupRole)) -> GroupMembership:
    require_active(session, actor)
    member = _membership(session, group_id, actor)
    if member is None:
        raise CollaborationNotFoundError("Group not found")
    if member.role not in roles:
        raise CollaborationForbiddenError("Group permission denied")
    return member


def _require_target(session: CollaborationSession, group_id: str, account_id: str) -> GroupMembership:
    member = _membership(session, group_id, account_id)
    if member is None:
        raise CollaborationNotFoundError("Group membership not found")
    return member


def _advance(session: CollaborationSession, group: Group, **changes) -> Group:
    groups, _ = group_ports(session)
    updated = replace(group, revision=group.revision + 1, **changes)
    groups.replace_group(updated, expected_revision=group.revision)
    return updated


def _withdraw_issued(groups: GroupRepository, group_id: str, inviter_id: str, *, only_admin: bool = False) -> None:
    for item in groups.group_invitations(group_id):
        if (item.inviter_id == inviter_id and item.state == InvitationState.PENDING
                and (not only_admin or item.role == GroupRole.ADMIN)):
            groups.save_group_invitation(item.close(InvitationState.WITHDRAWN))


class GroupsApi:
    def __init__(self, store: CollaborationStore, *, clock: Callable[[], datetime] | None = None) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def create(self, actor_id: str, name: str, *, description: str = "") -> Group:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            groups, _ = group_ports(session)
            group = Group(name, description)
            groups.insert_group(group)
            groups.save_membership(GroupMembership(group.id, actor_id, GroupRole.OWNER))
            return group

    def get(self, actor_id: str, group_id: str) -> Group:
        with self._store.transaction() as session:
            _require_member(session, group_id, actor_id)
            return require_group(session, group_id)

    def list_for(self, actor_id: str) -> tuple[Group, ...]:
        with self._store.transaction() as session:
            require_active(session, actor_id)
            groups, _ = group_ports(session)
            return tuple(sorted(groups.groups_for(actor_id), key=lambda group: (group.name.casefold(), group.id)))

    def list_members(self, actor_id: str, group_id: str) -> tuple[GroupMembership, ...]:
        with self._store.transaction() as session:
            _require_member(session, group_id, actor_id)
            groups, _ = group_ports(session)
            return tuple(sorted(groups.members_of(group_id), key=lambda member: member.account_id))

    def update(self, actor_id: str, group_id: str, *, expected_revision: int,
               name: str | None = None, description: str | None = None) -> Group:
        with self._store.transaction(write=True) as session:
            _require_member(session, group_id, actor_id, _MANAGERS)
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            updated = replace(group, name=group.name if name is None else name,
                              description=group.description if description is None else description)
            if updated == group:
                return group
            return _advance(session, group, name=updated.name, description=updated.description)

    def invite(self, actor_id: str, group_id: str, recipient_id: str, role: GroupRole = GroupRole.MEMBER, *,
               expected_revision: int, expires_at: datetime | None = None) -> GroupInvitation:
        with self._store.transaction(write=True) as session:
            inviter = _require_member(session, group_id, actor_id, _MANAGERS)
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            if (not isinstance(role, GroupRole) or role == GroupRole.OWNER
                    or (role == GroupRole.ADMIN and inviter.role != GroupRole.OWNER)):
                raise CollaborationForbiddenError("Group role cannot be invited")
            if not session.accounts.is_active(recipient_id) or _membership(session, group_id, recipient_id):
                raise InvalidCollaborationOperationError("Recipient cannot be invited")
            groups, _ = group_ports(session)
            now = self._clock()
            expires = expires_at if expires_at is not None else now + timedelta(days=7)
            if not isinstance(expires, datetime) or expires.utcoffset() is None or expires <= now:
                raise InvalidCollaborationOperationError("Invitation expiry must be a future, timezone-aware time")
            for existing in groups.group_invitations(group_id):
                if existing.recipient_id != recipient_id or existing.state != InvitationState.PENDING:
                    continue
                current = existing.at(now)
                if current.state == InvitationState.PENDING:
                    if current.inviter_id == actor_id and current.role == role:
                        return current
                    raise InvalidCollaborationOperationError("A pending group invitation already exists")
                groups.save_group_invitation(current)
            invitation = GroupInvitation(group_id, actor_id, recipient_id, role, expires)
            groups.save_group_invitation(invitation)
            _advance(session, group)
            return invitation

    def list_invitations(self, actor_id: str) -> tuple[GroupInvitationNotice, ...]:
        with self._store.transaction() as session:
            require_active(session, actor_id)
            groups, _ = group_ports(session)
            now = self._clock()
            notices = []
            for item in sorted(groups.group_invitations_for(actor_id), key=lambda item: (item.expires_at, item.id)):
                invitation = item.at(now)
                group = groups.get_group(item.group_id) if invitation.state == InvitationState.PENDING else None
                notices.append(GroupInvitationNotice(invitation, group.name if group else None,
                                                     group.revision if group else None))
            return tuple(notices)

    def respond(self, actor_id: str, invitation_id: str, *, accept: bool, expected_revision: int,
                expected_group_revision: int) -> GroupMembership | GroupInvitation:
        if type(accept) is not bool:
            raise InvalidCollaborationOperationError("Invitation decision must be a boolean")
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            groups, _ = group_ports(session)
            invitation = groups.get_group_invitation(invitation_id)
            if invitation is None or invitation.recipient_id != actor_id:
                raise CollaborationNotFoundError("Group invitation not found")
            group = require_group(session, invitation.group_id)
            _check_revision(expected_revision, invitation.revision)
            _check_revision(expected_group_revision, group.revision)
            invitation = invitation.at(self._clock())
            if invitation.state != InvitationState.PENDING:
                raise InvalidCollaborationOperationError("Group invitation is closed")
            if accept:
                roles = (GroupRole.OWNER,) if invitation.role == GroupRole.ADMIN else _MANAGERS
                _require_member(session, group.id, invitation.inviter_id, roles)
                if _membership(session, group.id, actor_id) is not None:
                    raise InvalidCollaborationOperationError("Recipient already belongs to this group")
                membership = GroupMembership(group.id, actor_id, invitation.role)
                groups.save_membership(membership)
            closed = invitation.close(InvitationState.ACCEPTED if accept else InvitationState.DECLINED)
            groups.save_group_invitation(closed)
            _advance(session, group)
            return membership if accept else closed

    def withdraw_invitation(self, actor_id: str, invitation_id: str, *, expected_revision: int,
                            expected_group_revision: int) -> GroupInvitation:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            groups, _ = group_ports(session)
            invitation = groups.get_group_invitation(invitation_id)
            if invitation is None:
                raise CollaborationNotFoundError("Group invitation not found")
            actor = _require_member(session, invitation.group_id, actor_id, _MANAGERS)
            if actor.role != GroupRole.OWNER and invitation.inviter_id != actor_id:
                raise CollaborationForbiddenError("Group invitation belongs to another inviter")
            group = require_group(session, invitation.group_id)
            _check_revision(expected_revision, invitation.revision)
            _check_revision(expected_group_revision, group.revision)
            withdrawn = invitation.at(self._clock()).close(InvitationState.WITHDRAWN)
            groups.save_group_invitation(withdrawn)
            _advance(session, group)
            return withdrawn

    def change_role(self, actor_id: str, group_id: str, account_id: str, role: GroupRole, *,
                    expected_revision: int) -> GroupMembership:
        with self._store.transaction(write=True) as session:
            _require_member(session, group_id, actor_id, (GroupRole.OWNER,))
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            target = _require_target(session, group_id, account_id)
            if not isinstance(role, GroupRole) or GroupRole.OWNER in (role, target.role):
                raise InvalidCollaborationOperationError("Use ownership transfer to change the owner")
            if target.role == role:
                return target
            groups, _ = group_ports(session)
            updated = replace(target, role=role)
            groups.save_membership(updated)
            if target.role == GroupRole.ADMIN and role == GroupRole.MEMBER:
                _withdraw_issued(groups, group_id, target.account_id)
            _advance(session, group)
            return updated

    def remove_member(self, actor_id: str, group_id: str, account_id: str, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            actor = _require_member(session, group_id, actor_id, _MANAGERS)
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            target = _require_target(session, group_id, account_id)
            if target.role == GroupRole.OWNER or (actor.role == GroupRole.ADMIN and target.role != GroupRole.MEMBER):
                raise CollaborationForbiddenError("Group member cannot be removed")
            self._remove(session, group, target)

    def leave(self, actor_id: str, group_id: str, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            member = _require_member(session, group_id, actor_id)
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            if member.role == GroupRole.OWNER:
                raise InvalidCollaborationOperationError("Transfer group ownership before leaving")
            self._remove(session, group, member)

    @staticmethod
    def _remove(session: CollaborationSession, group: Group, member: GroupMembership) -> None:
        groups, grants = group_ports(session)
        remove_group_grants(session, (item for item in grants.grants_for_group(group.id)
                                      if item.membership_id == member.id))
        groups.delete_membership(member.id)
        # A previous tenure cannot authorize invitations after the inviter rejoins.
        _withdraw_issued(groups, group.id, member.account_id)
        _advance(session, group)

    def transfer_ownership(self, actor_id: str, group_id: str, account_id: str, *, expected_revision: int) -> Group:
        with self._store.transaction(write=True) as session:
            owner = _require_member(session, group_id, actor_id, (GroupRole.OWNER,))
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            if account_id == actor_id:
                return group
            target = _require_target(session, group_id, account_id)
            require_active(session, target.account_id)
            groups, _ = group_ports(session)
            groups.save_membership(replace(owner, role=GroupRole.ADMIN))
            groups.save_membership(replace(target, role=GroupRole.OWNER))
            _withdraw_issued(groups, group_id, owner.account_id, only_admin=True)
            return _advance(session, group)

    def delete(self, actor_id: str, group_id: str, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            _require_member(session, group_id, actor_id, (GroupRole.OWNER,))
            group = require_group(session, group_id)
            _check_revision(expected_revision, group.revision)
            groups, grants = group_ports(session)
            remove_group_grants(session, grants.grants_for_group(group_id))
            groups.delete_group(group_id, expected_revision=expected_revision)
