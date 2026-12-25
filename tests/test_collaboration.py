from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from threading import Barrier

import pytest

from assistant_core import (
    AccessPolicy, Assignment, CollaborationApi, CollaborationForbiddenError, CollaborationNotFoundError,
    InvalidCollaborationOperationError, InvitationState, LinkTargetNotFoundError, MemoryCollaborationStore,
    MemoryLinkRepository, MemoryObjectResolver, ObjectKind, ObjectRef, Permission, Role,
    SharedTaskRevisionConflictError, Task, TaskPriority, TaskQuery, TaskStatus, create_assistant_core,
)
from assistant_core.exceptions import InvalidTaskOperationError


@pytest.fixture
def setup():
    store = MemoryCollaborationStore()
    for actor in ("alice", "bob", "carol", "dan"):
        store.set_active(actor)
    core = create_assistant_core(collaboration_store=store, shared_category_exists={11}.__contains__)
    return store, core.shared_tasks, core.collaboration


def join(tasks, collaboration, ref, actor="bob", role=Role.EDITOR, owner="alice"):
    invitation = collaboration.invite(owner, ref, actor, role, expected_revision=tasks.get(owner, ref).revision)
    return collaboration.respond(actor, invitation.id, accept=True, expected_revision=invitation.revision)


@pytest.mark.parametrize("actor,permissions", [
    ("alice", set(Permission)),
    ("bob", {Permission.VIEW, Permission.EDIT, Permission.PRIVATE_LINKS}),
    ("carol", {Permission.VIEW, Permission.PRIVATE_LINKS}),
    ("dan", set()),
])
def test_role_matrix(actor, permissions):
    ref = ObjectRef("namespace", ObjectKind.TASK, "task")
    policy = AccessPolicy(ref, "alice", (("bob", Role.EDITOR), ("carol", Role.VIEWER)))
    assert {permission for permission in Permission if policy.allows(actor, permission)} == permissions


def test_create_and_filter_with_stable_identity(setup):
    _, tasks, _ = setup
    draft = Task("  Work  ", due_date=date(2027, 1, 2), category_id=11, priority=TaskPriority.HIGH)
    created = tasks.create("alice", draft, scope_id="bob")
    assert created.ref == ObjectRef("bob", ObjectKind.TASK, draft.id)
    assert created.created_by == "alice" and created.task.title == "Work" and created.revision == 1
    with pytest.raises(CollaborationNotFoundError):
        tasks.get("bob", created.ref)
    draft.rename("Detached draft")
    created.task.rename("Detached result")
    assert tasks.get("alice", created.ref).task.title == "Work"
    tasks.create("alice", Task("Other"), scope_id="bob")
    first = tasks.list_for("alice", limit=1)
    second = tasks.list_for("alice", cursor=first.next_cursor)
    assert len(first.items) == len(second.items) == 1
    assert first.items[0].ref != second.items[0].ref
    assert tasks.list_for("bob").items == ()
    assert tasks.list_for("alice", TaskQuery(priority=TaskPriority.HIGH)).items[0].ref == created.ref


def test_invitation_envelope_accept_and_retry(setup):
    _, tasks, collaboration = setup
    task = tasks.create("alice", Task("Private title"), scope_id="home")
    invitation = collaboration.invite("alice", task.ref, "bob", Role.EDITOR, expected_revision=1)
    assert collaboration.invite("alice", task.ref, "bob", Role.EDITOR, expected_revision=1) == invitation
    assert tasks.get("alice", task.ref).revision == 1
    notice, = collaboration.list_invitations("bob")
    assert notice.state == InvitationState.PENDING and not hasattr(notice, "ref")
    with pytest.raises(CollaborationNotFoundError):
        tasks.get("bob", task.ref)
    with pytest.raises(CollaborationNotFoundError):
        collaboration.respond("dan", invitation.id, accept=True, expected_revision=1)
    with pytest.raises(SharedTaskRevisionConflictError):
        collaboration.respond("bob", invitation.id, accept=True, expected_revision=2)
    tasks.update("alice", task.ref, {"title": "Changed while pending"}, expected_revision=1)
    joined = collaboration.respond("bob", invitation.id, accept=True, expected_revision=1)
    assert joined.revision == 3 and joined.task.title == "Changed while pending"
    assert collaboration.respond("bob", invitation.id, accept=True, expected_revision=1) == joined


def test_concurrent_accepts_increase_task_revision_once(setup):
    _, tasks, collaboration = setup
    ref = tasks.create("alice", Task("Work"), scope_id="home").ref
    invitation = collaboration.invite("alice", ref, "bob", Role.EDITOR, expected_revision=1)
    start = Barrier(2)

    def accept():
        start.wait(timeout=5)
        return collaboration.respond("bob", invitation.id, accept=True, expected_revision=invitation.revision)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(accept) for _ in range(2)]
        assert [result.result(timeout=5).revision for result in results] == [2, 2]
    assert collaboration.get_policy("alice", ref).members == (("bob", Role.EDITOR),)


@pytest.mark.parametrize("action,state", [("decline", InvitationState.DECLINED),
                                          ("withdraw", InvitationState.WITHDRAWN),
                                          ("expire", InvitationState.EXPIRED)])
def test_closed_invitations_can_be_reissued(setup, action, state):
    store, tasks, _ = setup
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    collaboration = CollaborationApi(store, clock=lambda: now)
    task = tasks.create("alice", Task("Example"), scope_id="home")
    invitation = collaboration.invite("alice", task.ref, "bob", Role.VIEWER, expected_revision=1,
                                      expires_at=now + timedelta(seconds=1))
    if action == "decline":
        for _ in range(2):
            collaboration.respond("bob", invitation.id, accept=False, expected_revision=1)
    elif action == "withdraw":
        for _ in range(2):
            collaboration.withdraw_invitation("alice", invitation.id, expected_revision=1)
    else:
        now += timedelta(seconds=1)
    notice, = collaboration.list_invitations("bob")
    assert notice.state == state
    with pytest.raises(InvalidCollaborationOperationError):
        collaboration.respond("bob", invitation.id, accept=True, expected_revision=1)
    reissued = collaboration.invite("alice", task.ref, "bob", Role.EDITOR, expected_revision=1)
    assert reissued.id != invitation.id
    assert tasks.list_for("bob").items == () and tasks.get("alice", task.ref).revision == 1


def test_mutations_reuse_task_rules_and_noops(setup):
    _, tasks, collaboration = setup
    task = tasks.create("alice", Task("Work"), scope_id="home")
    joined = join(tasks, collaboration, task.ref)
    edited = tasks.update("bob", task.ref, {"title": "  Changed ", "category_id": 11}, expected_revision=2)
    assert edited.revision == 3 and edited.task.title == "Changed"
    assert tasks.update("bob", task.ref, {"title": " Changed "}, expected_revision=3) == edited
    done = tasks.change_status("bob", task.ref, TaskStatus.DONE, expected_revision=3)
    assert done.revision == 4 and done.task.completed_at is not None
    assert tasks.change_status("bob", task.ref, TaskStatus.DONE, expected_revision=4) == done
    with pytest.raises(InvalidTaskOperationError):
        tasks.update("bob", task.ref, {"title": "No"}, expected_revision=4)
    assert joined.task.title == "Work"
    with pytest.raises(CollaborationForbiddenError):
        tasks.delete("bob", task.ref, expected_revision=4)
    with pytest.raises(CollaborationForbiddenError):
        collaboration.invite("bob", task.ref, "dan", Role.EDITOR, expected_revision=4)


def test_assign_transfer_leave_revoke_and_no_restart_from_accepted_invite(setup):
    _, tasks, collaboration = setup
    ref = tasks.create("alice", Task("Work"), scope_id="home").ref
    join(tasks, collaboration, ref)
    invitation = collaboration.invite("alice", ref, "carol", Role.VIEWER, expected_revision=2)
    collaboration.respond("carol", invitation.id, accept=True, expected_revision=1)
    with pytest.raises(CollaborationForbiddenError):
        tasks.update("carol", ref, {"title": "No"}, expected_revision=3)
    with pytest.raises(InvalidCollaborationOperationError):
        tasks.set_assignees("alice", ref, ["dan"], expected_revision=3)
    policy = tasks.set_assignees("alice", ref, ["bob", "carol", "bob"], expected_revision=3)
    assert policy.assignments == {Assignment("bob"), Assignment("carol")}
    assert tasks.set_assignees("alice", ref, ["carol", "bob"], expected_revision=4) == policy
    with pytest.raises(InvalidCollaborationOperationError):
        collaboration.leave("alice", ref, expected_revision=4)
    policy = collaboration.transfer_ownership("alice", ref, "bob", expected_revision=4)
    assert policy.role_of("alice") == Role.EDITOR and policy.role_of("bob") == Role.OWNER
    assert tasks.get("bob", ref).created_by == "alice"
    assert collaboration.leave("carol", ref, expected_revision=5)
    assert not collaboration.leave("carol", ref, expected_revision=5)
    assert collaboration.get_policy("bob", ref).assignments == {Assignment("bob")}
    with pytest.raises(CollaborationNotFoundError):
        collaboration.respond("carol", invitation.id, accept=True, expected_revision=1)
    assert collaboration.revoke_access("bob", ref, "alice", expected_revision=6)
    assert not collaboration.revoke_access("bob", ref, "alice", expected_revision=6)
    assert tasks.get("bob", ref).revision == 7


def test_account_access_blocks_current_members_and_invitation_acceptance(setup):
    store, tasks, collaboration = setup
    ref = tasks.create("alice", Task("Work"), scope_id="home").ref
    pending = collaboration.invite("alice", ref, "carol", Role.VIEWER, expected_revision=1)
    join(tasks, collaboration, ref)
    tasks.set_assignees("alice", ref, ["bob"], expected_revision=2)
    store.set_active("bob", False)
    store.set_active("carol", False)
    with pytest.raises(CollaborationForbiddenError):
        tasks.get("bob", ref)
    with pytest.raises(CollaborationForbiddenError):
        collaboration.respond("carol", pending.id, accept=True, expected_revision=1)
    assert collaboration.get_policy("alice", ref).assignments == set()
    store.set_active("bob")
    assert tasks.get("bob", ref).revision == 3
    assert collaboration.get_policy("bob", ref).assignments == {Assignment("bob")}
    store.set_active("carol")
    store.set_active("alice", False)
    with pytest.raises(CollaborationForbiddenError):
        collaboration.respond("carol", pending.id, accept=True, expected_revision=1)
    assert tasks.update("bob", ref, {"title": "Still editable"}, expected_revision=3).revision == 4


@pytest.mark.parametrize("change", ["edit", "revoke", "demote"])
def test_concurrent_revision_and_access_checks(setup, change):
    _, tasks, collaboration = setup
    ref = tasks.create("alice", Task("Before"), scope_id="home").ref
    join(tasks, collaboration, ref)
    start = Barrier(2)

    def owner_operation():
        start.wait(timeout=5)
        if change == "revoke":
            collaboration.revoke_access("alice", ref, "bob", expected_revision=2)
        elif change == "demote":
            collaboration.change_role("alice", ref, "bob", Role.VIEWER, expected_revision=2)
        else:
            tasks.update("alice", ref, {"title": "Alice"}, expected_revision=2)

    def edit():
        start.wait(timeout=5)
        tasks.update("bob", ref, {"title": "Bob"}, expected_revision=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(operation) for operation in (owner_operation, edit)]
        failures = [future.exception(timeout=5) for future in outcomes]
    assert failures.count(None) == 1
    assert isinstance(next(error for error in failures if error), (
        SharedTaskRevisionConflictError, CollaborationForbiddenError, CollaborationNotFoundError,
    ))
    assert tasks.get("alice", ref).revision == 3
    if change != "edit" and failures[0] is None:
        assert tasks.get("alice", ref).task.title == "Before"


def test_atomic_rollback_and_successful_retry_of_promotion(setup, monkeypatch):
    store, tasks, collaboration = setup
    task = Task("Personal", description="Body", due_date=date(2027, 2, 1),
                priority=TaskPriority.HIGH, category_id=123)
    task.complete()
    ref = ObjectRef("original-namespace", ObjectKind.TASK, task.id)
    note = ObjectRef("personal-alice", ObjectKind.NOTE, "secret-note")
    store.register_personal_task("alice", ref, task, revision=4)
    store.register_personal_object("alice", note)
    collaboration.add_private_link("alice", ref, note)
    with pytest.raises(CollaborationNotFoundError):
        tasks.promote("bob", ref, expected_revision=4)
    with pytest.raises(SharedTaskRevisionConflictError):
        tasks.promote("alice", ref, expected_revision=3)

    finish = store.finish_promotion

    def fail(*args, **kwargs):
        finish(*args, **kwargs)
        raise RuntimeError("write failed")

    with monkeypatch.context() as context:
        context.setattr(store, "finish_promotion", fail)
        with pytest.raises(RuntimeError, match="write failed"):
            tasks.promote("alice", ref, expected_revision=4)
    assert store.load_personal("alice", ref).revision == 4
    assert tasks.list_for("alice").items == ()
    promoted = tasks.promote("alice", ref, expected_revision=4, shared_category_id=11)
    assert promoted.ref == ref and promoted.task == replace(task, category_id=11) and promoted.revision == 1
    assert store.load_personal("alice", ref) is None
    assert tasks.promote("alice", ref, expected_revision=4) == promoted
    assert collaboration.list_private_links("alice", ref).items == (note,)


def test_private_links_per_actor_and_cleanup(setup):
    store, tasks, collaboration = setup
    ref = tasks.create("alice", Task("Work"), scope_id="home").ref
    join(tasks, collaboration, ref, role=Role.VIEWER)
    note = ObjectRef("alice-private", ObjectKind.NOTE, "alice-note")
    event = ObjectRef("bob-private", ObjectKind.EVENT, "bob-event")
    store.register_personal_object("alice", note)
    store.register_personal_object("bob", event)
    collaboration.add_private_link("alice", ref, note)
    assert collaboration.list_private_links("bob", ref).items == ()
    assert collaboration.list_private_links("bob", ref).next_cursor is None
    with pytest.raises(LinkTargetNotFoundError):
        collaboration.add_private_link("bob", ref, note)
    collaboration.add_private_link("bob", ref, event)
    assert collaboration.list_private_links("bob", event).items == (ref,)
    assert collaboration.list_private_links("alice", ref).items == (note,)
    assert tasks.get("alice", ref).revision == 2
    collaboration.revoke_access("alice", ref, "bob", expected_revision=2)
    join(tasks, collaboration, ref, role=Role.VIEWER)
    assert collaboration.list_private_links("bob", ref).items == ()
    tasks.delete("alice", ref, expected_revision=4)
    assert collaboration.list_private_links("alice", note).items == ()


def test_legacy_factory_and_links_api_remain_available():
    task = ObjectRef("old", ObjectKind.TASK, "1")
    note = ObjectRef("old", ObjectKind.NOTE, "2")
    core = create_assistant_core(link_repository=MemoryLinkRepository(), object_resolver=MemoryObjectResolver([task, note]))
    assert core.collaboration is None and core.shared_tasks is None
    assert core.tasks.create("Personal").title == "Personal"
    core.links.add(task, note)
    assert core.links.list_for(note).items == (task,)
