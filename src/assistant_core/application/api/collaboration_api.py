from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from assistant_core.application.api.links_api import LinksApi
from assistant_core.application.api.shared_tasks_api import (
    check_revision, require_active, require_policy, require_task, save_policy_change,
)
from assistant_core.domain.collaboration import (
    AccessPolicy, Invitation, InvitationNotice, InvitationState, Permission, Role, SharedTask,
)
from assistant_core.domain.links import Link, LinkPage, ObjectKind, ObjectRef
from assistant_core.exceptions import (
    CollaborationForbiddenError, CollaborationNotFoundError, InvalidCollaborationOperationError,
)
from assistant_core.ports.collaboration import CollaborationSession, CollaborationStore


def _member_role(role: Role) -> None:
    if not isinstance(role, Role) or role == Role.OWNER:
        raise InvalidCollaborationOperationError("Expected editor or viewer role")


class CollaborationApi:
    def __init__(self, store: CollaborationStore, *, clock: Callable[[], datetime] | None = None):
        self._store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def get_policy(self, actor_id: str, ref: ObjectRef) -> AccessPolicy:
        with self._store.transaction() as session:
            policy = require_policy(session, actor_id, ref, Permission.VIEW)
            return replace(policy, assignments=frozenset(item for item in policy.assignments
                                                        if session.accounts.is_active(item.account_id)))

    def invite(self, actor_id: str, ref: ObjectRef, recipient_id: str, role: Role, *,
               expected_revision: int, expires_at: datetime | None = None) -> Invitation:
        with self._store.transaction(write=True) as session:
            policy = require_policy(session, actor_id, ref, Permission.MANAGE)
            check_revision(expected_revision, require_task(session, ref).revision)
            _member_role(role)
            if policy.direct_role_of(recipient_id) is not None or not session.accounts.is_active(recipient_id):
                raise InvalidCollaborationOperationError("Recipient cannot be invited")
            now = self._clock()
            pending = session.collaboration.find_pending(ref, recipient_id)
            if pending is not None:
                current = pending.at(now)
                if current.state == InvitationState.PENDING and current.inviter_id == actor_id:
                    if current.role == role:
                        return current
                    raise InvalidCollaborationOperationError("Withdraw the existing invitation first")
                if current.state == InvitationState.PENDING:
                    current = current.close(InvitationState.WITHDRAWN)
                session.collaboration.save_invitation(current)
            expires_at = expires_at if expires_at is not None else now + timedelta(days=7)
            if expires_at.utcoffset() is None or expires_at <= now:
                raise InvalidCollaborationOperationError("Invitation expiry must be a future, timezone-aware time")
            invitation = Invitation(ref, actor_id, recipient_id, role, expires_at)
            session.collaboration.save_invitation(invitation)
            return invitation

    def list_invitations(self, actor_id: str) -> tuple[InvitationNotice, ...]:
        with self._store.transaction() as session:
            require_active(session, actor_id)
            now = self._clock()
            invitations = session.collaboration.invitations_for(actor_id)
            return tuple(InvitationNotice.from_invitation(item.at(now))
                         for item in sorted(invitations, key=lambda item: (item.expires_at, item.id)))

    def respond(self, actor_id: str, invitation_id: str, *, accept: bool,
                expected_revision: int) -> SharedTask | InvitationNotice:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            invitation = session.collaboration.get_invitation(invitation_id)
            if invitation is None or invitation.recipient_id != actor_id:
                raise CollaborationNotFoundError("Invitation not found")
            invitation = invitation.at(self._clock())
            if accept and invitation.state == InvitationState.ACCEPTED:
                require_policy(session, actor_id, invitation.ref, Permission.VIEW)
                return require_task(session, invitation.ref)
            if not accept and invitation.state == InvitationState.DECLINED:
                return InvitationNotice.from_invitation(invitation)
            if invitation.state != InvitationState.PENDING:
                raise InvalidCollaborationOperationError("Invitation is closed")
            check_revision(expected_revision, invitation.revision)
            if not accept:
                declined = invitation.close(InvitationState.DECLINED)
                session.collaboration.save_invitation(declined)
                return InvitationNotice.from_invitation(declined)
            policy = session.collaboration.get_policy(invitation.ref)
            if policy is None or policy.owner_id != invitation.inviter_id:
                raise InvalidCollaborationOperationError("Invitation is no longer authorized")
            require_active(session, invitation.inviter_id)
            task = require_task(session, invitation.ref)
            if policy.direct_role_of(actor_id) is not None:
                raise InvalidCollaborationOperationError("Recipient already has individual access")
            save_policy_change(session, task, policy, policy.with_role(actor_id, invitation.role))
            session.collaboration.save_invitation(invitation.close(InvitationState.ACCEPTED))
            return require_task(session, task.ref)

    def withdraw_invitation(self, actor_id: str, invitation_id: str, *, expected_revision: int) -> Invitation:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            invitation = session.collaboration.get_invitation(invitation_id)
            if invitation is None:
                raise CollaborationNotFoundError("Invitation not found")
            require_policy(session, actor_id, invitation.ref, Permission.MANAGE)
            check_revision(expected_revision, require_task(session, invitation.ref).revision)
            current = invitation.at(self._clock())
            if current.state == InvitationState.PENDING:
                current = current.close(InvitationState.WITHDRAWN)
            elif current.state not in (InvitationState.WITHDRAWN, InvitationState.EXPIRED):
                raise InvalidCollaborationOperationError("Invitation is already resolved")
            if current != invitation:
                session.collaboration.save_invitation(current)
            return current

    def change_role(self, actor_id: str, ref: ObjectRef, member_id: str, role: Role, *,
                    expected_revision: int) -> AccessPolicy:
        _member_role(role)
        with self._store.transaction(write=True) as session:
            policy = require_policy(session, actor_id, ref, Permission.MANAGE)
            task = require_task(session, ref)
            check_revision(expected_revision, task.revision)
            if policy.direct_role_of(member_id) not in (Role.VIEWER, Role.EDITOR):
                raise InvalidCollaborationOperationError("Expected an accepted non-owner participant")
            return save_policy_change(session, task, policy, policy.with_role(member_id, role))

    def transfer_ownership(self, actor_id: str, ref: ObjectRef, new_owner_id: str, *,
                           expected_revision: int) -> AccessPolicy:
        with self._store.transaction(write=True) as session:
            policy = require_policy(session, actor_id, ref, Permission.MANAGE)
            task = require_task(session, ref)
            check_revision(expected_revision, task.revision)
            if new_owner_id == actor_id:
                return policy
            if policy.role_of(new_owner_id) is None or not session.accounts.is_active(new_owner_id):
                raise InvalidCollaborationOperationError("New owner must be an eligible participant")
            return save_policy_change(session, task, policy, policy.transfer_to(new_owner_id))

    def revoke_access(self, actor_id: str, ref: ObjectRef, member_id: str, *, expected_revision: int) -> bool:
        with self._store.transaction(write=True) as session:
            policy = require_policy(session, actor_id, ref, Permission.MANAGE)
            return self._remove_member(session, policy, member_id, expected_revision)

    def leave(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> bool:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            policy = session.collaboration.get_policy(ref)
            if policy is None or policy.role_of(actor_id) is None:
                return False
            return self._remove_member(session, policy, actor_id, expected_revision)

    @staticmethod
    def _remove_member(session: CollaborationSession, policy: AccessPolicy,
                       member_id: str, expected_revision: int) -> bool:
        if policy.role_of(member_id) is None:
            return False
        if member_id == policy.owner_id:
            raise InvalidCollaborationOperationError("Transfer ownership before leaving")
        task = require_task(session, policy.ref)
        check_revision(expected_revision, task.revision)
        if session.grants is not None:
            for grant in session.grants.grants_for_object(policy.ref):
                if grant.account_id == member_id:
                    session.grants.delete_grant(policy.ref, grant.membership_id)
        save_policy_change(session, task, policy, policy.without_member(member_id))
        if session.private_links is not None:
            session.private_links.delete_for(policy.ref, actor_id=member_id)
        return True

    def add_private_link(self, actor_id: str, left: ObjectRef, right: ObjectRef) -> Link:
        with self._store.transaction(write=True) as session:
            return self._links(session, actor_id).add(left, right)

    def remove_private_link(self, actor_id: str, left: ObjectRef, right: ObjectRef) -> bool:
        with self._store.transaction(write=True) as session:
            return self._links(session, actor_id).remove(left, right)

    def list_private_links(self, actor_id: str, ref: ObjectRef, *, kind: ObjectKind | None = None,
                           limit: int = 50, cursor: ObjectRef | None = None) -> LinkPage:
        with self._store.transaction() as session:
            return self._links(session, actor_id).list_for(ref, kind=kind, limit=limit, cursor=cursor)

    @staticmethod
    def _links(session: CollaborationSession, actor_id: str) -> LinksApi:
        require_active(session, actor_id)
        if session.private_links is None:
            raise InvalidCollaborationOperationError("Private links are unavailable")
        return LinksApi(session.private_links.repository_for(actor_id), _PrivateResolver(session, actor_id))


class _PrivateResolver:
    def __init__(self, session: CollaborationSession, actor_id: str) -> None:
        self._session = session
        self._actor_id = actor_id

    def visible(self, refs: Collection[ObjectRef]) -> set[ObjectRef]:
        visible, personal = set(), []
        for ref in refs:
            policy = self._session.collaboration.get_policy(ref)
            if policy is None:
                personal.append(ref)
            elif policy.allows(self._actor_id, Permission.PRIVATE_LINKS):
                visible.add(ref)
        if personal:
            store = self._session.private_links
            visible.update(store.personal_resolver_for(self._actor_id).visible(personal))
        return visible
