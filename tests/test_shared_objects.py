from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Barrier

import pytest

from assistant_core import (
    AccessPreviewConflictError, CollaborationForbiddenError, CollaborationNotFoundError, EventInput, GroupRole,
    InvalidCollaborationOperationError, MemoryCollaborationStore, Note, NoteQuery, ObjectKind, ObjectRef,
    Recurrence, Role, SharedEvent, SharedNote, SharedTaskRevisionConflictError, Task, UpcomingOptions,
    create_assistant_core, new_schedule, update_schedule,
)


@pytest.fixture
def shared():
    store = MemoryCollaborationStore()
    for account in ("alice", "bob", "carol", "dan"):
        store.set_active(account)
    return store, create_assistant_core(collaboration_store=store)


def invite(core, value, account, role, owner="alice"):
    invitation = core.collaboration.invite(owner, value.ref, account, role, expected_revision=value.revision)
    assert core.collaboration.respond_object(
        account, invitation.id, accept=True, expected_revision=invitation.revision
    ) == value.ref
    return invitation


def group_join(core, group, account, owner="alice"):
    grant = core.groups.invite(owner, group.id, account, GroupRole.MEMBER, expected_revision=group.revision)
    notice = next(item for item in core.groups.list_invitations(account) if item.invitation.id == grant.id)
    core.groups.respond(account, grant.id, accept=True, expected_revision=grant.revision,
                        expected_group_revision=notice.group_revision)
    return core.groups.get(owner, group.id)


def event(day=1, title="Stand-up", **fields):
    return EventInput(day=date(2035, 1, day), title=title, start_time="10:00", end_time="11:00", **fields)


def note(core, title, owner="alice"):
    return core.shared_notes.create(owner, Note(title=title), scope_id=owner)


def test_note_revision_invitation_and_personal_pin(shared):
    _, core = shared
    api = core.shared_notes
    value = api.create("alice", Note(title="Shared", pinned=True), scope_id="alice")
    assert value.note.pinned is False
    invitation = core.collaboration.invite("alice", value.ref, "bob", Role.EDITOR, expected_revision=value.revision)
    assert not core.collaboration.list_invitations("bob")
    assert core.collaboration.list_object_invitations("bob", kind=ObjectKind.NOTE)[0].id == invitation.id
    with pytest.raises(CollaborationNotFoundError):
        core.collaboration.respond("bob", invitation.id, accept=True, expected_revision=invitation.revision)
    with pytest.raises(CollaborationNotFoundError):
        api.get("bob", value.ref)
    assert core.collaboration.respond_object(
        "bob", invitation.id, accept=True, expected_revision=invitation.revision
    ) == value.ref
    with pytest.raises(SharedTaskRevisionConflictError):
        api.update("bob", value.ref, expected_revision=value.revision, body="stale")
    updated = api.update("bob", value.ref, expected_revision=api.get("bob", value.ref).revision, body="new markdown")
    assert api.get("alice", value.ref) == updated
    invite(core, updated, "carol", Role.VIEWER)
    with pytest.raises(CollaborationForbiddenError):
        api.update("carol", value.ref, expected_revision=updated.revision, body="hidden")
    assert api.list_for("dan", NoteQuery(text="new markdown")) == []
    assert api.list_for("bob", NoteQuery(text="new markdown"))[0].note.body == "new markdown"
    with pytest.raises(CollaborationForbiddenError):
        api.delete("bob", value.ref, expected_revision=updated.revision)


def test_group_change_role_outside_group_preserves_sources_assignments_and_links(shared):
    store, core = shared
    task = core.shared_tasks.create("alice", Task(title="Shared"), scope_id="alice")
    invite(core, task, "bob", Role.VIEWER)
    group = group_join(core, core.groups.create("carol", "Group"), "bob", owner="carol")
    group = group_join(core, group, "alice", owner="carol")
    (source,) = core.object_grants.grant(
        "alice", task.ref, group.id, Role.VIEWER, account_ids=["bob"],
        expected_object_revision=core.shared_tasks.get("alice", task.ref).revision, expected_group_revision=group.revision,
    )
    private_ref = ObjectRef("bob", ObjectKind.NOTE, "private")
    store.register_personal_object("bob", private_ref)
    core.collaboration.add_private_link("bob", task.ref, private_ref)
    core.shared_tasks.set_assignees("alice", task.ref, ["bob"],
                                    expected_revision=core.shared_tasks.get("alice", task.ref).revision)
    core.groups.leave("alice", group.id, expected_revision=group.revision)
    group = core.groups.get("carol", group.id)
    task = core.shared_tasks.get("alice", task.ref)
    updated = core.object_grants.change_role(
        "alice", task.ref, group.id, source.membership_id, Role.EDITOR,
        expected_object_revision=task.revision, expected_group_revision=group.revision,
    )
    assert updated.membership_id == source.membership_id
    policy = core.collaboration.get_policy("alice", task.ref)
    assert policy.role_of("bob") == Role.EDITOR
    assert policy.direct_role_of("bob") == Role.VIEWER
    assert {item.account_id for item in policy.assignments} == {"bob"}
    assert core.collaboration.list_private_links("bob", task.ref).items == (private_ref,)
    with pytest.raises(CollaborationForbiddenError):
        core.object_grants.grant("alice", task.ref, group.id, Role.VIEWER,
                                 expected_object_revision=task.revision + 1, expected_group_revision=group.revision)
    with pytest.raises(CollaborationNotFoundError):
        core.object_grants.change_role("alice", task.ref, group.id, "absent", Role.VIEWER,
                                       expected_object_revision=task.revision + 1, expected_group_revision=group.revision)


def test_note_group_access_and_direct_access_survive_independent_revokes(shared):
    _, core = shared
    api = core.shared_notes
    value = note(core, "Group note")
    invite(core, value, "bob", Role.VIEWER)
    group = group_join(core, core.groups.create("alice", "Group"), "bob")
    core.object_grants.grant("alice", value.ref, group.id, Role.EDITOR, account_ids=["bob"],
                             expected_group_revision=group.revision, expected_object_revision=api.get("alice", value.ref).revision)
    current = api.get("bob", value.ref)
    assert core.collaboration.revoke_direct("alice", value.ref, "bob", expected_revision=current.revision)
    assert api.get("bob", value.ref).note.title == "Group note"
    core.groups.remove_member("alice", group.id, "bob", expected_revision=group.revision)
    with pytest.raises(CollaborationNotFoundError):
        api.get("bob", value.ref)


def test_calendar_preview_move_permissions_and_independent_event_role(shared):
    _, core = shared
    calendars, events = core.shared_calendars, core.shared_events
    calendar = calendars.create("alice", " Team ", scope_id="alice")
    invite(core, calendar, "bob", Role.EDITOR)
    invite(core, calendars.get("alice", calendar.ref), "carol", Role.VIEWER)
    value = events.create("alice", event(), scope_id="alice")
    invite(core, value, "bob", Role.VIEWER)
    invite(core, events.get("alice", value.ref), "dan", Role.VIEWER)
    preview = events.preview_calendar("alice", value.ref, calendar.ref)
    assert dict(preview.before) == {"bob": Role.VIEWER, "dan": Role.VIEWER}
    assert dict(preview.after) == {"bob": Role.EDITOR, "carol": Role.VIEWER, "dan": Role.VIEWER}
    with pytest.raises(CollaborationNotFoundError):
        events.get("carol", value.ref)
    placed = events.move_to_calendar("alice", preview)
    assert placed.ref == value.ref
    assert events.get("dan", value.ref).calendar is None
    assert calendars.list_for("bob")[0].name == "Team"
    assert not calendars.list_for("dan")
    with pytest.raises(CollaborationNotFoundError):
        events.schedule("dan", date(2035, 1, 1), date(2035, 1, 3), calendar=calendar.ref)
    with pytest.raises(CollaborationForbiddenError):
        events.update("carol", value.ref, 1, event(title="viewer"), expected_revision=placed.revision)
    updated = events.update("bob", value.ref, 1, event(title="editor"), expected_revision=placed.revision)
    assert updated.event.title == "editor"
    core.collaboration.revoke_direct("alice", calendar.ref, "bob",
                                     expected_revision=calendars.get("alice", calendar.ref).revision)
    assert core.collaboration.get_policy("alice", value.ref).role_of("bob") == Role.VIEWER
    with pytest.raises(InvalidCollaborationOperationError):
        calendars.delete("alice", calendar.ref, expected_revision=calendars.get("alice", calendar.ref).revision)
    detached = events.move_to_calendar("alice", events.preview_calendar("alice", value.ref, None))
    assert detached.ref == value.ref
    with pytest.raises(CollaborationNotFoundError):
        events.get("carol", value.ref)
    assert events.get("dan", value.ref).calendar is None


def test_stale_calendar_preview_cannot_publish_event(shared):
    _, core = shared
    calendar = core.shared_calendars.create("alice", "Team", scope_id="alice")
    value = core.shared_events.create("alice", event(), scope_id="alice")
    preview = core.shared_events.preview_calendar("alice", value.ref, calendar.ref)
    invite(core, calendar, "bob", Role.VIEWER)
    with pytest.raises(AccessPreviewConflictError):
        core.shared_events.move_to_calendar("alice", preview)
    with pytest.raises(CollaborationNotFoundError):
        core.shared_events.get("bob", value.ref)
    assert core.shared_events.get("alice", value.ref).calendar is None


def test_recurring_edits_keep_identity_and_exceptions_across_segments(shared):
    _, core = shared
    api = core.shared_events
    value = api.create("alice", event(recurrence=Recurrence(frequency="daily", count=6)), scope_id="alice")
    one = api.update("alice", value.ref, 1, event(8, "Moved"), expected_revision=value.revision,
                     occurrence_day=date(2035, 1, 4), scope="one")
    api.delete("alice", value.ref, expected_revision=one.revision, segment_id=1,
               occurrence_day=date(2035, 1, 5), scope="one")
    current = api.get("alice", value.ref)
    following = api.update("alice", value.ref, 1, event(3, "New title"), expected_revision=current.revision,
                           occurrence_day=date(2035, 1, 3), scope="following")
    assert following.event.id != 1
    assert following.event.series_id == 1
    dates = api.schedule("alice", date(2035, 1, 1), date(2035, 1, 8))
    assert [item.event.day.day for item in dates] == [1, 2, 3, 6, 8]
    assert {item.ref for item in dates} == {value.ref}
    assert dates[-1].event.occurrence_day == date(2035, 1, 4)
    with pytest.raises(SharedTaskRevisionConflictError):
        api.delete("alice", value.ref, expected_revision=current.revision, segment_id=1,
                   occurrence_day=date(2035, 1, 1), scope="all")
    all_edit = api.update("alice", value.ref, following.event.id, event(3, "Whole series"),
                          expected_revision=following.revision, occurrence_day=date(2035, 1, 3), scope="all")
    assert api.schedule("alice", date(2035, 1, 8), date(2035, 1, 8))[0].event.title == "Whole series"
    assert all_edit.ref == value.ref


def test_event_promotion_moves_schedule_and_preserves_legacy_refs(shared):
    store, core = shared
    source = note(core, "Agenda")
    legacy = ObjectRef("alice", ObjectKind.EVENT_SERIES, "42")
    schedule, next_id, result = new_schedule(event(recurrence=Recurrence(frequency="daily", count=3), category_id=17))
    schedule, next_id, _ = update_schedule(schedule, next_id, result.id, event(6, category_id=18),
                                            occurrence_day=date(2035, 1, 2), scope="one")
    store.register_personal_snapshot(SharedEvent(legacy, schedule, "alice", revision=7, next_segment_id=next_id))
    core.collaboration.add_private_link("alice", source.ref, legacy)
    with pytest.raises(CollaborationNotFoundError):
        core.shared_events.promote("bob", legacy, expected_revision=7)
    promoted = core.shared_events.promote("alice", legacy, expected_revision=7)
    assert promoted.ref == legacy and promoted.revision == 8
    assert core.collaboration.list_private_links("alice", source.ref).items == (legacy,)
    assert store.load_personal_object("alice", legacy) is None
    upcoming = UpcomingOptions(now=datetime(2035, 1, 1, 9), nearest=True)
    assert len(core.shared_events.upcoming("alice", upcoming)) == 1
    assert core.shared_events.upcoming("bob", upcoming) == []
    moved = core.shared_events.schedule("alice", date(2035, 1, 6), date(2035, 1, 6))[0]
    assert moved.ref == legacy and moved.event.category_id is None and moved.event.occurrence_day.day == 2
    assert promoted.schedule.segments[0].category_id is None


def test_linked_access_preview_all_skips_foreign_objects_and_hides_personal_until_confirmed(shared):
    store, core = shared
    task = core.shared_tasks.create("alice", Task(title="Project"), scope_id="alice")
    invite(core, task, "bob", Role.EDITOR)
    my_note = Note(title="Private plan", body="Private draft", pinned=True, category_id=27, revision=3)
    target = ObjectRef("alice", ObjectKind.NOTE, my_note.id)
    store.register_personal_snapshot(SharedNote(target, my_note, "alice"))
    other = note(core, "Foreign note", "carol")
    invite(core, other, "alice", Role.EDITOR, "carol")
    core.collaboration.add_private_link("alice", task.ref, target)
    core.collaboration.add_private_link("alice", task.ref, other.ref)
    with pytest.raises(CollaborationNotFoundError):
        core.linked_access.preview("alice", task.ref, targets=[other.ref])
    preview = core.linked_access.preview("alice", task.ref, role=Role.EDITOR)
    assert [(item.title, item.personal, item.recipients) for item in preview.targets] == [
        ("Private plan", True, (("bob", Role.EDITOR),)),
    ]
    with pytest.raises(CollaborationForbiddenError):
        core.linked_access.preview("bob", task.ref)
    with pytest.raises(InvalidCollaborationOperationError):
        core.linked_access.apply("alice", preview)
    assert core.shared_notes.list_for("bob") == []
    assert core.collaboration.list_private_links("bob", task.ref).items == ()
    assert core.linked_access.list_targets("bob", task.ref) == ()
    core.linked_access.apply("alice", preview, confirm_promotion=True)
    published = core.shared_notes.get("bob", target)
    assert store.load_personal_object("alice", target) is None
    assert published.note.body == "Private draft" and not published.note.pinned and published.note.category_id is None
    assert core.collaboration.list_private_links("bob", task.ref).items == ()
    assert core.linked_access.list_targets("bob", task.ref) == (target,)
    with pytest.raises(CollaborationNotFoundError):
        core.shared_notes.get("bob", other.ref)


def test_linked_roles_are_capped_and_independent_on_downgrade_and_revoke(shared):
    _, core = shared
    a = core.shared_tasks.create("alice", Task(title="A"), scope_id="alice")
    b = core.shared_events.create("alice", event(), scope_id="alice")
    target = note(core, "Target")
    for source in (a, b):
        invite(core, source, "bob", Role.EDITOR)
        core.collaboration.add_private_link("alice", source.ref, target.ref)
        core.linked_access.apply("alice", core.linked_access.preview("alice", source.ref, role=Role.EDITOR))
    current = core.shared_notes.get("alice", target.ref)
    invite(core, current, "bob", Role.VIEWER)
    core.collaboration.change_role("alice", a.ref, "bob", Role.VIEWER,
                                   expected_revision=core.shared_tasks.get("alice", a.ref).revision)
    assert core.collaboration.get_policy("alice", target.ref).role_of("bob") == Role.EDITOR
    core.collaboration.remove_private_link("alice", b.ref, target.ref)
    assert core.collaboration.get_policy("alice", target.ref).role_of("bob") == Role.VIEWER
    core.collaboration.change_role("alice", a.ref, "bob", Role.EDITOR,
                                   expected_revision=core.shared_tasks.get("alice", a.ref).revision)
    assert core.linked_access.list_for("alice", target.ref)[0].recipients == (("bob", Role.VIEWER),)
    assert core.linked_access.revoke("alice", a.ref, target.ref, account_id="bob",
                                     expected_revision=core.shared_notes.get("alice", target.ref).revision)
    assert core.collaboration.get_policy("alice", target.ref).role_of("bob") == Role.VIEWER
    assert core.collaboration.revoke_direct("alice", target.ref, "bob",
                                            expected_revision=core.shared_notes.get("alice", target.ref).revision)
    assert core.shared_notes.list_for("bob") == []


def test_cycles_cannot_propagate_inherited_access_or_keep_it_alive(shared):
    _, core = shared
    task = core.shared_tasks.create("alice", Task(title="A"), scope_id="alice")
    target = note(core, "B")
    meeting = core.shared_events.create("alice", event(), scope_id="alice")
    invite(core, task, "bob", Role.VIEWER)
    for left, right in ((task.ref, target.ref), (target.ref, meeting.ref), (meeting.ref, task.ref)):
        core.collaboration.add_private_link("alice", left, right)
    core.linked_access.apply("alice", core.linked_access.preview("alice", task.ref, targets=[target.ref]))
    assert core.linked_access.apply("alice", core.linked_access.preview("alice", target.ref, targets=[meeting.ref])) == ()
    with pytest.raises(CollaborationNotFoundError):
        core.shared_events.get("bob", meeting.ref)
    core.collaboration.revoke_direct("alice", task.ref, "bob",
                                     expected_revision=core.shared_tasks.get("alice", task.ref).revision)
    assert core.shared_notes.list_for("bob") == []
    assert core.linked_access.list_for("alice", target.ref) == ()


def test_confirming_stale_link_selection_is_atomic(shared):
    _, core = shared
    task = core.shared_tasks.create("alice", Task(title="A"), scope_id="alice")
    invite(core, task, "bob", Role.VIEWER)
    targets = [note(core, title) for title in ("First", "Second")]
    for target in targets:
        core.collaboration.add_private_link("alice", task.ref, target.ref)
    preview = core.linked_access.preview("alice", task.ref)
    core.shared_notes.update("alice", targets[-1].ref, expected_revision=targets[-1].revision, body="changed")
    with pytest.raises(AccessPreviewConflictError):
        core.linked_access.apply("alice", preview)
    assert core.shared_notes.list_for("bob") == []


def test_note_content_and_access_race_with_same_revision(shared):
    _, core = shared
    value = note(core, "Note")
    invite(core, value, "bob", Role.EDITOR)
    revision = core.shared_notes.get("alice", value.ref).revision
    barrier = Barrier(2)

    def attempt(operation):
        barrier.wait()
        try:
            operation()
            return True
        except SharedTaskRevisionConflictError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        edit = pool.submit(attempt, lambda: core.shared_notes.update(
            "alice", value.ref, expected_revision=revision, body="save",
        ))
        role = pool.submit(attempt, lambda: core.collaboration.change_role(
            "alice", value.ref, "bob", Role.VIEWER, expected_revision=revision,
        ))
    assert edit.result() != role.result()
    assert core.shared_notes.get("alice", value.ref).revision == revision + 1


def test_calendar_role_is_separate_from_group_sources_and_can_feed_an_explicit_rule(shared):
    _, core = shared
    api = core.shared_events
    calendar = core.shared_calendars.create("alice", "Team", scope_id="alice")
    invite(core, calendar, "bob", Role.EDITOR)
    meeting = api.create("alice", event(), scope_id="alice")
    api.move_to_calendar("alice", api.preview_calendar("alice", meeting.ref, calendar.ref))
    target = note(core, "Agenda")
    core.collaboration.add_private_link("alice", meeting.ref, target.ref)
    assert core.linked_access.preview("alice", meeting.ref).targets[0].recipients == ()
    core.linked_access.apply("alice", core.linked_access.preview(
        "alice", meeting.ref, role=Role.EDITOR, include_calendar=True,
    ))
    group = group_join(core, core.groups.create("alice", "Group"), "bob")
    core.object_grants.grant(
        "alice", meeting.ref, group.id, Role.VIEWER, account_ids=["bob"],
        expected_object_revision=api.get("alice", meeting.ref).revision, expected_group_revision=group.revision,
    )
    policy = core.collaboration.get_policy("alice", meeting.ref)
    assert dict(policy.calendar_roles)["bob"] == Role.EDITOR
    assert dict(policy.group_roles)["bob"] == Role.VIEWER
    snapshot = api.preview_calendar("alice", meeting.ref, None)
    assert dict(snapshot.after)["bob"] == Role.VIEWER
    api.move_to_calendar("alice", snapshot)
    assert core.collaboration.get_policy("alice", target.ref).role_of("bob") == Role.VIEWER
    core.groups.remove_member("alice", group.id, "bob", expected_revision=group.revision)
    assert core.shared_notes.list_for("bob") == []


def test_replacing_recurrence_keeps_compatible_exceptions_and_canonical_ref(shared):
    _, core = shared
    api = core.shared_events
    value = api.create("alice", event(recurrence=Recurrence(frequency="daily", count=4)), scope_id="alice")
    moved = api.update("alice", value.ref, 1, event(7, "Exception"), expected_revision=value.revision,
                       occurrence_day=date(2035, 1, 3), scope="one")
    after = api.update(
        "alice", value.ref, 1, event(recurrence=Recurrence(frequency="daily", interval=2, count=3)),
        expected_revision=moved.revision, occurrence_day=date(2035, 1, 1), scope="all",
    )
    assert after.ref == value.ref and after.event.id != 1 and after.event.series_id == 1
    dates = api.schedule("alice", date(2035, 1, 1), date(2035, 1, 7))
    assert [(item.event.day.day, item.event.title) for item in dates] == [
        (1, "Stand-up"), (5, "Stand-up"), (7, "Exception"),
    ]
    standalone = api.update(
        "alice", value.ref, after.event.id, event(recurrence=None), expected_revision=after.revision,
        occurrence_day=date(2035, 1, 1), scope="all",
    )
    assert standalone.ref == value.ref and standalone.event.series_id is None


def test_owner_transfer_withdraws_linked_rules_but_keeps_direct_access(shared):
    _, core = shared
    source = core.shared_tasks.create("alice", Task(title="A"), scope_id="alice")
    target = note(core, "Shared")
    invite(core, source, "bob", Role.EDITOR)
    invite(core, target, "carol", Role.VIEWER)
    core.collaboration.add_private_link("alice", source.ref, target.ref)
    core.linked_access.apply("alice", core.linked_access.preview("alice", source.ref))
    target = core.shared_notes.get("alice", target.ref)
    core.collaboration.transfer_ownership("alice", target.ref, "carol", expected_revision=target.revision)
    assert core.linked_access.list_for("carol", target.ref) == ()
    assert core.shared_notes.get("alice", target.ref).note.title == "Shared"
    with pytest.raises(CollaborationNotFoundError):
        core.shared_notes.get("bob", target.ref)


def test_concurrent_confirmation_and_source_revoke_cannot_leave_dependent_access(shared):
    _, core = shared
    task = core.shared_tasks.create("alice", Task(title="A"), scope_id="alice")
    invite(core, task, "bob", Role.EDITOR)
    target = note(core, "Target")
    core.collaboration.add_private_link("alice", task.ref, target.ref)
    confirmation = core.linked_access.preview("alice", task.ref, role=Role.EDITOR)
    barrier = Barrier(2)

    def apply():
        barrier.wait()
        try:
            core.linked_access.apply("alice", confirmation)
        except AccessPreviewConflictError:
            pass

    def revoke():
        barrier.wait()
        core.collaboration.revoke_direct("alice", task.ref, "bob", expected_revision=confirmation.source_revision)

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = (pool.submit(apply), pool.submit(revoke))
        for job in jobs:
            job.result()
    assert core.shared_notes.list_for("bob") == []
    assert core.linked_access.list_for("alice", target.ref) == ()
