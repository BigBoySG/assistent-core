from collections import defaultdict
from dataclasses import replace

from assistant_core.domain.collaboration import Permission, Role, strongest_role, weakest_role
from assistant_core.domain.links import ObjectKind
from assistant_core.domain.shared_objects import SharedNote
from assistant_core.exceptions import (
    CollaborationForbiddenError, CollaborationNotFoundError, InvalidCollaborationOperationError,
    SharedTaskRevisionConflictError,
)


def require_active(session, actor_id):
    if not session.accounts.is_active(actor_id):
        raise CollaborationForbiddenError("Planner access is unavailable")


def require_policy(session, actor_id, ref, permission: Permission):
    require_active(session, actor_id)
    policy = session.collaboration.get_policy(ref)
    if policy is None or policy.role_of(actor_id) is None:
        raise CollaborationNotFoundError("Shared object not found")
    if not policy.allows(actor_id, permission):
        raise CollaborationForbiddenError("Insufficient role")
    return policy


def require_task(session, ref):
    task = session.tasks.get(ref)
    if task is None:
        raise CollaborationNotFoundError("Shared task not found")
    return task


def check_revision(expected, actual):
    if type(expected) is not int or expected < 1:
        raise InvalidCollaborationOperationError("Expected revision must be a positive integer")
    if expected != actual:
        raise SharedTaskRevisionConflictError(expected, actual)


def require_object(session, ref, model):
    value = session.objects.get_object(ref) if session.objects is not None else None
    if not isinstance(value, model):
        raise CollaborationNotFoundError("Shared object not found")
    return value


def revision_of(session, ref):
    if ref.kind == ObjectKind.TASK:
        return require_task(session, ref).revision
    value = session.objects.get_object(ref) if session.objects is not None else None
    revision = value.revision if value is not None else (
        session.granted_objects.revision_of(ref) if session.granted_objects is not None else None
    )
    if revision is None:
        raise CollaborationNotFoundError("Shared object not found")
    return revision


def advance_revision(session, ref, revision):
    if ref.kind == ObjectKind.TASK:
        task = require_task(session, ref)
        session.tasks.replace(replace(task, revision=revision + 1), expected_revision=revision)
        return
    value = session.objects.get_object(ref) if session.objects is not None else None
    if value is None:
        session.granted_objects.bump_revision(ref, expected_revision=revision)
    else:
        updated = (replace(value, note=replace(value.note, revision=revision + 1))
                   if isinstance(value, SharedNote) else replace(value, revision=revision + 1))
        session.objects.replace_object(updated, expected_revision=revision)


def calendar_roles(session, calendar):
    if calendar is None:
        return ()
    policy = session.collaboration.get_policy(calendar)
    if policy is None:
        return ()
    return tuple(sorted((account, role) for account, role in (
        (policy.owner_id, Role.EDITOR), *policy.effective_members
    ) if session.accounts.is_active(account)))


def remove_lost_links(session, before, after):
    if session.private_links is not None:
        for account, _ in before.effective_members:
            if after.role_of(account) is None:
                session.private_links.delete_for(before.ref, actor_id=account)


def reconcile_access(session, *, advanced=(), affected=()):
    """Rebuild calendar and linked projections within the caller's write transaction."""
    events = () if session.objects is None else (
        *session.objects.list_objects(ObjectKind.EVENT), *session.objects.list_objects(ObjectKind.EVENT_SERIES),
    )
    calendars = {event.ref: calendar_roles(session, event.calendar) for event in events}
    affected = set(affected)
    targets = affected | calendars.keys()
    linked = defaultdict(dict)
    if session.linked_access is not None:
        for rule in session.linked_access.list_rules():
            targets.add(rule.target)
            source = session.collaboration.get_policy(rule.source)
            target = session.collaboration.get_policy(rule.target)
            if (source is None or target is None or
                    source.owner_id != rule.approved_by or target.owner_id != rule.approved_by):
                session.linked_access.delete_rule(rule.source, rule.target)
                affected.add(rule.target)
                continue
            recipients = []
            for account, ceiling in rule.recipients:
                current = source.base_role_of(account, include_calendar=False)
                if rule.include_calendar:
                    current = strongest_role(current, dict(calendars.get(rule.source, ())).get(account))
                role = weakest_role(current, ceiling)
                if role is not None and session.accounts.is_active(account):
                    recipients.append((account, role))
                    target_roles = linked[rule.target]
                    target_roles[account] = strongest_role(role, target_roles.get(account))
            if tuple(recipients) != rule.recipients:
                if recipients:
                    session.linked_access.save_rule(replace(rule, recipients=tuple(recipients),
                                                            revision=rule.revision + 1))
                else:
                    session.linked_access.delete_rule(rule.source, rule.target)
                affected.add(rule.target)
    for ref in sorted(targets):
        before = session.collaboration.get_policy(ref)
        if before is None:
            continue
        after = before.with_sources(calendar_roles=calendars.get(ref, ()),
                                    linked_roles=tuple(linked[ref].items()))
        if after != before or ref in affected:
            if ref not in advanced:
                advance_revision(session, ref, revision_of(session, ref))
            session.collaboration.save_policy(after)
            remove_lost_links(session, before, after)


def reconcile_shared_access(session):
    """Refresh projections after a host-side access change in the same write transaction."""
    reconcile_access(session)


def save_access(session, before, after, *, revision, force=False):
    if before == after and not force:
        return after
    advance_revision(session, before.ref, revision)
    session.collaboration.save_policy(after)
    reconcile_access(session, advanced=(before.ref,))
    result = session.collaboration.get_policy(before.ref)
    remove_lost_links(session, before, result)
    return result


def delete_access(session, ref):
    if session.private_links is not None:
        session.private_links.delete_for(ref)
    if session.grants is not None:
        for grant in session.grants.grants_for_object(ref):
            session.grants.delete_grant(ref, grant.membership_id)
    session.collaboration.delete_policy(ref)
