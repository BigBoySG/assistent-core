from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import replace

from assistant_core.application.api.shared_tasks_api import (
    check_revision, require_policy, require_task,
)
from assistant_core.domain.collaboration import Permission, Role, strongest_role
from assistant_core.domain.groups import Group, GroupMembership, ObjectGrant
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.exceptions import (
    CollaborationForbiddenError, CollaborationNotFoundError, GroupRevisionConflictError,
    InvalidCollaborationOperationError,
)
from assistant_core.ports.collaboration import CollaborationSession, CollaborationStore
from assistant_core.ports.groups import GroupRepository, ObjectGrantRepository


def group_ports(session: CollaborationSession) -> tuple[GroupRepository, ObjectGrantRepository]:
    if session.groups is None or session.grants is None:
        raise InvalidCollaborationOperationError("Group storage is unavailable")
    return session.groups, session.grants


def require_group(session: CollaborationSession, group_id: str) -> Group:
    groups, _ = group_ports(session)
    group = groups.get_group(group_id)
    if group is None:
        raise CollaborationNotFoundError("Group not found")
    return group


def check_group_revision(expected: int, actual: int) -> None:
    if type(expected) is not int or expected != actual:
        raise GroupRevisionConflictError(expected, actual)


def object_revision(session: CollaborationSession, ref: ObjectRef) -> int:
    if ref.kind == ObjectKind.TASK:
        return require_task(session, ref).revision
    revision = session.granted_objects.revision_of(ref) if session.granted_objects is not None else None
    if revision is None:
        raise CollaborationNotFoundError("Shared object not found")
    return revision


def sync_grants(session: CollaborationSession, ref: ObjectRef, *, expected_revision: int) -> None:
    """Rebuild the policy projection and commit one revision for this object's source changes."""
    _, grants = group_ports(session)
    revision = object_revision(session, ref)
    check_revision(expected_revision, revision)
    policy = session.collaboration.get_policy(ref)
    if policy is None:
        raise CollaborationNotFoundError("Shared object policy not found")
    roles: dict[str, Role] = {}
    for grant in grants.grants_for_object(ref):
        roles[grant.account_id] = strongest_role(grant.role, roles.get(grant.account_id))
    after = policy.with_group_roles(tuple(roles.items()))
    if ref.kind == ObjectKind.TASK:
        task = require_task(session, ref)
        session.tasks.replace(replace(task, revision=revision + 1), expected_revision=revision)
    else:
        session.granted_objects.bump_revision(ref, expected_revision=revision)
    session.collaboration.save_policy(after)
    if session.private_links is not None:
        for account, _ in policy.group_roles:
            if after.role_of(account) is None:
                session.private_links.delete_for(ref, actor_id=account)


def remove_group_grants(session: CollaborationSession, grants: Iterable[ObjectGrant]) -> None:
    """Used by group deletion and membership removal within their write transaction."""
    _, repository = group_ports(session)
    by_object = defaultdict(list)
    for grant in grants:
        by_object[grant.ref].append(grant)
    for ref, removed in by_object.items():
        revision = object_revision(session, ref)
        for grant in removed:
            repository.delete_grant(ref, grant.membership_id)
        sync_grants(session, ref, expected_revision=revision)


def eligible_members(session: CollaborationSession, group_id: str, actor_id: str) -> dict[str, GroupMembership]:
    groups, _ = group_ports(session)
    members = {member.account_id: member for member in groups.members_of(group_id)
               if session.accounts.is_active(member.account_id)}
    if actor_id not in members:
        raise CollaborationForbiddenError("Accepted group membership is required")
    return members


def _selected_accounts(account_ids: Collection[str]) -> set[str]:
    if isinstance(account_ids, str) or any(not isinstance(account, str) or not account.strip()
                                           for account in account_ids):
        raise InvalidCollaborationOperationError("Select a collection of account IDs")
    return set(account_ids)


class ObjectGrantsApi:
    def __init__(self, store: CollaborationStore) -> None:
        self._store = store

    def list_for(self, actor_id: str, ref: ObjectRef) -> tuple[ObjectGrant, ...]:
        with self._store.transaction() as session:
            require_policy(session, actor_id, ref, Permission.MANAGE)
            object_revision(session, ref)
            _, grants = group_ports(session)
            return tuple(sorted(grants.grants_for_object(ref), key=lambda item: (item.group_id, item.account_id)))

    def grant(self, actor_id: str, ref: ObjectRef, group_id: str, role: Role, *,
              expected_group_revision: int, expected_object_revision: int,
              account_ids: Collection[str] | None = None) -> tuple[ObjectGrant, ...]:
        """None selects the current active membership snapshot; an empty selection grants nothing."""
        if not isinstance(role, Role) or role == Role.OWNER:
            raise InvalidCollaborationOperationError("Group grants require editor or viewer role")
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.MANAGE)
            members = eligible_members(session, group_id, actor_id)
            check_group_revision(expected_group_revision, require_group(session, group_id).revision)
            check_revision(expected_object_revision, object_revision(session, ref))
            selected = set(members) if account_ids is None else _selected_accounts(account_ids)
            if selected - members.keys():
                raise InvalidCollaborationOperationError("All recipients must be active group members")
            _, grants = group_ports(session)
            previous = {item.membership_id: item for item in grants.grants_for_object(ref)}
            result = tuple(ObjectGrant(ref, group_id, members[account].id, account, role)
                           for account in sorted(selected))
            changed = [item for item in result if previous.get(item.membership_id) != item]
            for item in changed:
                grants.save_grant(item)
            if changed:
                sync_grants(session, ref, expected_revision=expected_object_revision)
            return result

    def revoke(self, actor_id: str, ref: ObjectRef, group_id: str, *, expected_group_revision: int,
               expected_object_revision: int, account_ids: Collection[str] | None = None) -> tuple[ObjectGrant, ...]:
        """Revoke this group's sources only, even when the object owner has left the group."""
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.MANAGE)
            check_group_revision(expected_group_revision, require_group(session, group_id).revision)
            check_revision(expected_object_revision, object_revision(session, ref))
            _, grants = group_ports(session)
            selected = None if account_ids is None else _selected_accounts(account_ids)
            removed = tuple(item for item in grants.grants_for_object(ref)
                            if item.group_id == group_id and (selected is None or item.account_id in selected))
            for item in removed:
                grants.delete_grant(ref, item.membership_id)
            if removed:
                sync_grants(session, ref, expected_revision=expected_object_revision)
            return removed
