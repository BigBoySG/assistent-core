from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from assistant_core import (
    CollaborationForbiddenError, CollaborationNotFoundError, CollaborationSession, GroupRevisionConflictError,
    GroupRole, GroupsApi, InvalidCollaborationOperationError, InvitationState, LinkTargetNotFoundError,
    MemoryCollaborationStore, ObjectKind, ObjectRef, Role, SharedTaskRevisionConflictError, Task,
    create_assistant_core,
)


@pytest.fixture
def setup():
    store = MemoryCollaborationStore()
    for actor in ("alice", "bob", "carol", "dan"):
        store.set_active(actor)
    return store, create_assistant_core(collaboration_store=store)


def join(groups, group_id, account="bob", role=GroupRole.MEMBER, inviter="alice"):
    group = groups.get(inviter, group_id)
    invite = groups.invite(inviter, group_id, account, role, expected_revision=group.revision)
    notice = next(item for item in groups.list_invitations(account) if item.invitation.id == invite.id)
    return groups.respond(account, invite.id, accept=True, expected_revision=invite.revision,
                          expected_group_revision=notice.group_revision)


def grant(core, ref, group_id, role, accounts=None, actor="alice"):
    return core.object_grants.grant(
        actor, ref, group_id, role, account_ids=accounts,
        expected_group_revision=core.groups.get(actor, group_id).revision,
        expected_object_revision=core.shared_tasks.get(actor, ref).revision,
    )


def give_direct(core, ref, account, role):
    invitation = core.collaboration.invite("alice", ref, account, role,
                                           expected_revision=core.shared_tasks.get("alice", ref).revision)
    core.collaboration.respond(account, invitation.id, accept=True, expected_revision=invitation.revision)


def test_group_roles_multiple_memberships_and_transfer(setup):
    _, core = setup
    groups = core.groups
    first = groups.create("alice", "  Team  ")
    second = groups.create("alice", "Friends")
    bob = join(groups, first.id, role=GroupRole.ADMIN)
    other_bob = join(groups, second.id)
    assert first.name == "Team" and bob.id != other_bob.id
    assert {group.id for group in groups.list_for("bob")} == {first.id, second.id}
    member = join(groups, first.id, "carol", inviter="bob")
    current = groups.get("bob", first.id)
    with pytest.raises(CollaborationForbiddenError):
        groups.change_role("bob", first.id, "carol", GroupRole.ADMIN, expected_revision=current.revision)
    with pytest.raises(CollaborationForbiddenError):
        groups.update("carol", first.id, name="Forbidden", expected_revision=current.revision)
    with pytest.raises(CollaborationNotFoundError):
        groups.list_members("dan", first.id)
    renamed = groups.update("bob", first.id, name=" Project ", expected_revision=current.revision)
    assert renamed.name == "Project"
    promoted = groups.change_role("alice", first.id, "carol", GroupRole.ADMIN, expected_revision=renamed.revision)
    assert promoted.id == member.id
    current = groups.get("alice", first.id)
    with pytest.raises(InvalidCollaborationOperationError):
        groups.leave("alice", first.id, expected_revision=current.revision)
    transferred = groups.transfer_ownership("alice", first.id, "bob", expected_revision=current.revision)
    roles = {item.account_id: item.role for item in groups.list_members("bob", first.id)}
    assert roles == {"alice": GroupRole.ADMIN, "bob": GroupRole.OWNER, "carol": GroupRole.ADMIN}
    with pytest.raises(CollaborationForbiddenError):
        groups.remove_member("alice", first.id, "carol", expected_revision=transferred.revision)
    groups.leave("alice", first.id, expected_revision=transferred.revision)
    assert [group.id for group in groups.list_for("alice")] == [second.id]


def test_group_invitations_decline_expiry_permissions_and_revisions(setup):
    store, _ = setup
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    groups = GroupsApi(store, clock=lambda: now)
    group = groups.create("alice", "Team")
    first = groups.invite("alice", group.id, "bob", expected_revision=1)
    notice, = groups.list_invitations("bob")
    assert (notice.group_name, notice.group_revision) == ("Team", 2)
    with pytest.raises(CollaborationNotFoundError):
        groups.respond("carol", first.id, accept=True, expected_revision=1, expected_group_revision=2)
    with pytest.raises(GroupRevisionConflictError):
        groups.respond("bob", first.id, accept=True, expected_revision=1, expected_group_revision=1)
    declined = groups.respond("bob", first.id, accept=False, expected_revision=1, expected_group_revision=2)
    assert declined.state == InvitationState.DECLINED
    with pytest.raises(GroupRevisionConflictError):
        groups.respond("bob", first.id, accept=True, expected_revision=1, expected_group_revision=3)
    short = groups.invite("alice", group.id, "bob", expected_revision=3, expires_at=now + timedelta(seconds=1))
    now += timedelta(seconds=1)
    assert any(item.invitation.state == InvitationState.EXPIRED for item in groups.list_invitations("bob"))
    with pytest.raises(InvalidCollaborationOperationError):
        groups.respond("bob", short.id, accept=True, expected_revision=1, expected_group_revision=4)
    admin = join(groups, group.id, role=GroupRole.ADMIN)
    current = groups.get("bob", group.id)
    pending = groups.invite("bob", group.id, "carol", expected_revision=current.revision)
    current = groups.get("alice", group.id)
    groups.change_role("alice", group.id, "bob", GroupRole.MEMBER, expected_revision=current.revision)
    assert groups.list_invitations("carol")[0].invitation.state == InvitationState.WITHDRAWN
    assert groups.list_invitations("carol")[0].invitation.id == pending.id and admin.role == GroupRole.ADMIN


def test_snapshot_role_independence_and_rejoin(setup):
    _, core = setup
    group = core.groups.create("alice", "Team")
    first = join(core.groups, group.id, role=GroupRole.ADMIN)
    task = core.shared_tasks.create("alice", Task("Work"), scope_id="team")
    grants = grant(core, task.ref, group.id, Role.VIEWER)
    assert {item.account_id for item in grants} == {"alice", "bob"}
    assert core.shared_tasks.list_for("bob").items[0].ref == task.ref
    with pytest.raises(CollaborationForbiddenError):
        core.shared_tasks.update("bob", task.ref, {"title": "Forbidden"}, expected_revision=2)
    join(core.groups, group.id, "carol")
    assert core.shared_tasks.list_for("carol").items == ()
    current = core.groups.get("bob", group.id)
    core.groups.leave("bob", group.id, expected_revision=current.revision)
    second = join(core.groups, group.id)
    assert first.id != second.id
    assert core.shared_tasks.list_for("bob").items == ()
    selected, = grant(core, task.ref, group.id, Role.EDITOR, ["bob"])
    assert selected.membership_id == second.id
    revision = core.shared_tasks.get("bob", task.ref).revision
    assert core.shared_tasks.update("bob", task.ref, {"title": "Updated"}, expected_revision=revision).task.title == "Updated"
    assert core.shared_tasks.list_for("carol").items == ()


def test_multiple_sources_cleanup_only_on_last_source(setup):
    store, core = setup
    first = core.groups.create("alice", "Team")
    second = core.groups.create("alice", "Friends")
    join(core.groups, first.id)
    join(core.groups, second.id)
    ref = core.shared_tasks.create("alice", Task("Work"), scope_id="team").ref
    grant(core, ref, first.id, Role.EDITOR, ["bob"])
    grant(core, ref, second.id, Role.VIEWER, ["bob"])
    give_direct(core, ref, "bob", Role.VIEWER)
    assert core.collaboration.get_policy("alice", ref).role_of("bob") == Role.EDITOR
    core.shared_tasks.set_assignees("alice", ref, ["bob"],
                                   expected_revision=core.shared_tasks.get("alice", ref).revision)
    note = ObjectRef("bob", ObjectKind.NOTE, "private")
    store.register_personal_object("bob", note)
    core.collaboration.add_private_link("bob", ref, note)
    with pytest.raises(LinkTargetNotFoundError):
        core.collaboration.list_private_links("alice", note)
    core.groups.remove_member("alice", first.id, "bob",
                             expected_revision=core.groups.get("alice", first.id).revision)
    policy = core.collaboration.get_policy("alice", ref)
    assert policy.role_of("bob") == Role.VIEWER and policy.assignments
    assert core.collaboration.list_private_links("bob", ref).items == (note,)
    core.groups.delete("alice", second.id, expected_revision=core.groups.get("alice", second.id).revision)
    assert core.collaboration.get_policy("alice", ref).role_of("bob") == Role.VIEWER
    assert core.collaboration.list_private_links("bob", ref).items
    with pytest.raises(CollaborationNotFoundError):
        core.groups.get("bob", second.id)
    core.collaboration.revoke_access("alice", ref, "bob", expected_revision=core.shared_tasks.get("alice", ref).revision)
    assert not core.collaboration.get_policy("alice", ref).assignments
    assert not core.collaboration.list_private_links("bob", note).items


def test_explicit_revoke_and_deletion_purge_group_sources(setup):
    store, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    ref = core.shared_tasks.create("alice", Task("Work"), scope_id="team").ref
    grant(core, ref, group.id, Role.EDITOR, ["bob"])
    core.shared_tasks.set_assignees("alice", ref, ["bob"], expected_revision=2)
    note = ObjectRef("bob", ObjectKind.NOTE, "private")
    store.register_personal_object("bob", note)
    core.collaboration.add_private_link("bob", ref, note)
    removed, = core.object_grants.revoke(
        "alice", ref, group.id, expected_group_revision=core.groups.get("alice", group.id).revision,
        expected_object_revision=3, account_ids=["bob"],
    )
    assert removed.account_id == "bob"
    assert not core.collaboration.get_policy("alice", ref).assignments
    assert not core.collaboration.list_private_links("bob", note).items
    grant(core, ref, group.id, Role.EDITOR, ["bob"])
    core.shared_tasks.delete("alice", ref, expected_revision=5)
    core.groups.delete("alice", group.id, expected_revision=core.groups.get("alice", group.id).revision)
    assert core.groups.list_for("bob") == ()


def test_group_grants_require_both_permissions_and_cannot_share_personal_data(setup):
    store, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id, role=GroupRole.ADMIN)
    task = Task("Personal")
    personal = ObjectRef("alice", ObjectKind.TASK, task.id)
    store.register_personal_task("alice", personal, task)
    revision = core.groups.get("alice", group.id).revision
    with pytest.raises(CollaborationNotFoundError):
        core.object_grants.grant("alice", personal, group.id, Role.VIEWER, expected_group_revision=revision,
                                 expected_object_revision=1)
    shared = core.shared_tasks.create("alice", Task("Shared"), scope_id="alice")
    grant(core, shared.ref, group.id, Role.EDITOR, ["bob"])
    with pytest.raises(CollaborationForbiddenError):
        core.object_grants.grant("bob", shared.ref, group.id, Role.VIEWER, expected_group_revision=revision,
                                 expected_object_revision=2)
    with pytest.raises(InvalidCollaborationOperationError):
        grant(core, shared.ref, group.id, Role.VIEWER, ["dan"])
    assert core.shared_tasks.list_for("dan").items == ()


def test_generalized_object_revision_port(setup):
    store, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    ref = ObjectRef("workspace", ObjectKind.FILE, "file-id")
    store.register_shared_object(ref, "alice")
    revision = core.groups.get("alice", group.id).revision
    core.object_grants.grant("alice", ref, group.id, Role.EDITOR, expected_group_revision=revision,
                             expected_object_revision=1, account_ids=["bob"])
    with pytest.raises(SharedTaskRevisionConflictError):
        core.object_grants.revoke("alice", ref, group.id, expected_group_revision=revision,
                                  expected_object_revision=1)
    assert core.collaboration.get_policy("bob", ref).role_of("bob") == Role.EDITOR
    core.groups.delete("alice", group.id, expected_revision=revision)
    with pytest.raises(CollaborationNotFoundError):
        core.collaboration.get_policy("bob", ref)
    assert store.revision_of(ref) == 3


def test_membership_revocation_races_with_grant(setup):
    _, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    ref = core.shared_tasks.create("alice", Task("Work"), scope_id="team").ref
    revision = core.groups.get("alice", group.id).revision
    start = Barrier(2)

    def remove():
        start.wait(timeout=5)
        core.groups.remove_member("alice", group.id, "bob", expected_revision=revision)

    def issue():
        start.wait(timeout=5)
        try:
            core.object_grants.grant("alice", ref, group.id, Role.EDITOR, account_ids=["bob"],
                                     expected_group_revision=revision, expected_object_revision=1)
        except GroupRevisionConflictError:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(action) for action in (remove, issue)]
        for result in futures:
            result.result(timeout=5)
    assert not core.object_grants.list_for("alice", ref)
    assert core.shared_tasks.list_for("bob").items == ()


def test_grant_mutations_compare_object_revision_even_if_effective_role_is_unchanged(setup):
    _, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    ref = core.shared_tasks.create("alice", Task("Work"), scope_id="team").ref
    give_direct(core, ref, "bob", Role.EDITOR)
    group_revision = core.groups.get("alice", group.id).revision
    start = Barrier(2)

    def issue(role):
        start.wait(timeout=5)
        try:
            core.object_grants.grant("alice", ref, group.id, role, account_ids=["bob"],
                                     expected_group_revision=group_revision, expected_object_revision=2)
        except SharedTaskRevisionConflictError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(issue, (Role.VIEWER, Role.EDITOR))) == [False, True]
    assert core.shared_tasks.get("alice", ref).revision == 3
    assert core.collaboration.get_policy("bob", ref).role_of("bob") == Role.EDITOR


def test_old_collaboration_session_still_supports_individual_access(setup):
    store, _ = setup

    class LegacyStore:
        @contextmanager
        def transaction(self, *, write=False):
            with store.transaction(write=write) as session:
                yield CollaborationSession(session.tasks, session.collaboration, session.accounts,
                                           session.promotion, session.private_links)

    core = create_assistant_core(collaboration_store=LegacyStore())
    ref = core.shared_tasks.create("alice", Task("Legacy"), scope_id="home").ref
    give_direct(core, ref, "bob", Role.VIEWER)
    policy = core.collaboration.get_policy("bob", ref)
    assert policy.members == policy.effective_members == (("bob", Role.VIEWER),)
    assert core.shared_tasks.get("bob", ref).task.title == "Legacy"
    with pytest.raises(InvalidCollaborationOperationError, match="Group storage is unavailable"):
        core.groups.create("alice", "Unavailable")


def test_group_deletion_rolls_back_all_objects_and_private_links_on_write_failure():
    class FailingStore(MemoryCollaborationStore):
        broken = None

        def replace(self, task, *, expected_revision):
            if task.ref == self.broken:
                raise RuntimeError("Injected write failure")
            return super().replace(task, expected_revision=expected_revision)

    store = FailingStore()
    for actor in ("alice", "bob"):
        store.set_active(actor)
    core = create_assistant_core(collaboration_store=store)
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    refs = [core.shared_tasks.create("alice", Task(f"Object {index}"), scope_id="team").ref
            for index in range(2)]
    note = ObjectRef("bob", ObjectKind.NOTE, "private")
    store.register_personal_object("bob", note)
    for ref in refs:
        grant(core, ref, group.id, Role.VIEWER, ["bob"])
        core.shared_tasks.set_assignees("alice", ref, ["bob"], expected_revision=2)
        core.collaboration.add_private_link("bob", ref, note)
    store.broken = refs[1]
    revision = core.groups.get("alice", group.id).revision
    with pytest.raises(RuntimeError, match="Injected write failure"):
        core.groups.delete("alice", group.id, expected_revision=revision)
    assert core.groups.get("bob", group.id).revision == revision
    assert set(core.collaboration.list_private_links("bob", note).items) == set(refs)
    for ref in refs:
        assert core.shared_tasks.get("bob", ref).revision == 3
        assert core.collaboration.get_policy("bob", ref).assignments
    store.broken = None
    core.groups.delete("alice", group.id, expected_revision=revision)
    assert not core.collaboration.list_private_links("bob", note).items
    assert not core.shared_tasks.list_for("bob").items
    for ref in refs:
        assert core.shared_tasks.get("alice", ref).revision == 4
        assert not core.collaboration.get_policy("alice", ref).assignments


def test_legacy_revoke_clears_all_sources_for_that_object_only(setup):
    _, core = setup
    group = core.groups.create("alice", "Team")
    join(core.groups, group.id)
    one = core.shared_tasks.create("alice", Task("One"), scope_id="team").ref
    two = core.shared_tasks.create("alice", Task("Two"), scope_id="team").ref
    for ref in (one, two):
        grant(core, ref, group.id, Role.VIEWER, ["bob"])
    give_direct(core, one, "bob", Role.EDITOR)
    assert core.collaboration.leave("bob", one, expected_revision=3)
    assert [item.ref for item in core.shared_tasks.list_for("bob").items] == [two]
    assert core.groups.get("bob", group.id).id == group.id
    assert not core.object_grants.list_for("alice", one)
