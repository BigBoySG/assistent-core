from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from assistant_core import (
    EventSchedule, InvalidLinkOperationError, Link, LinkPage, LinksApi, LinkTargetNotFoundError,
    MemoryLinkRepository, MemoryNoteRepository, MemoryObjectResolver, ObjectKind, ObjectRef,
    create_assistant_core,
)
from assistant_core.core import AssistantCore


def ref(kind, object_id="42", scope="personal"):
    return ObjectRef(scope, kind, object_id)


@pytest.mark.parametrize(("left_kind", "right_kind"), [
    (ObjectKind.TASK, ObjectKind.NOTE),
    (ObjectKind.TASK, ObjectKind.EVENT),
    (ObjectKind.NOTE, ObjectKind.EVENT),
    (ObjectKind.TASK, ObjectKind.EVENT_SERIES),
    (ObjectKind.NOTE, ObjectKind.EVENT_SERIES),
])
def test_supported_pairs_are_bidirectional_and_unique(left_kind, right_kind):
    left, right = ref(left_kind), ref(right_kind)
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([left, right]))

    created = links.add(left, right)
    assert created == links.add(right, left) == links.add(left, right)
    assert (created.left, created.right) == tuple(sorted((left, right)))
    assert links.list_for(left) == LinkPage((right,))
    assert links.list_for(right) == LinkPage((left,))

    assert links.remove(right, left) is True
    assert links.remove(left, right) is False
    assert links.list_for(left) == links.list_for(right) == LinkPage(())


@pytest.mark.parametrize(("left_kind", "right_kind"), [
    (ObjectKind.TASK, ObjectKind.TASK),
    (ObjectKind.NOTE, ObjectKind.NOTE),
    (ObjectKind.EVENT, ObjectKind.EVENT),
    (ObjectKind.EVENT, ObjectKind.EVENT_SERIES),
    (ObjectKind.EVENT_SERIES, ObjectKind.EVENT_SERIES),
])
def test_unsupported_pairs(left_kind, right_kind):
    with pytest.raises(InvalidLinkOperationError, match="Unsupported link pair"):
        Link(ref(left_kind), ref(right_kind))


@pytest.mark.parametrize(("scope", "kind", "object_id"), [
    ("", ObjectKind.TASK, "id"), ("personal", ObjectKind.NOTE, " "),
    ("personal", "event_occurrence", "id"), ("personal", ObjectKind.TASK, 1),
])
def test_invalid_reference(scope, kind, object_id):
    with pytest.raises(InvalidLinkOperationError):
        ObjectRef(scope, kind, object_id)


def test_links_distinguish_scopes_and_event_kinds():
    task = ref(ObjectKind.TASK)
    other_task = ref(ObjectKind.TASK, scope="other-account")
    event = ref(ObjectKind.EVENT)
    series = ref(ObjectKind.EVENT_SERIES)
    shared_series = ref(ObjectKind.EVENT_SERIES, scope="workspace")
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([
        task, other_task, event, series, shared_series,
    ]))

    for target in (shared_series, series, event):
        links.add(task, target)
    links.add(other_task, event)
    assert links.list_for(task) == LinkPage((event, series, shared_series))
    assert links.list_for(other_task) == LinkPage((event,))
    assert links.list_for(task, kind=ObjectKind.EVENT_SERIES) == LinkPage((series, shared_series))
    assert links.remove(task, event)
    assert links.list_for(series) == LinkPage((task,))
    assert links.list_for(event) == LinkPage((other_task,))


def test_private_edges_depend_on_repository_context_even_with_visible_endpoints():
    task = ref(ObjectKind.TASK, scope="workspace")
    note = ref(ObjectKind.NOTE)
    resolver = MemoryObjectResolver([task, note])
    private_links = LinksApi(MemoryLinkRepository(), resolver)
    other_links = LinksApi(MemoryLinkRepository(), resolver)

    private_links.add(task, note)
    assert private_links.list_for(task) == LinkPage((note,))
    assert other_links.list_for(task) == LinkPage(())
    assert other_links.remove(task, note) is False


def test_unavailable_and_absent_endpoints_have_the_same_result():
    task = ref(ObjectKind.TASK)
    note = ref(ObjectKind.NOTE)
    missing = ref(ObjectKind.NOTE, "missing")
    repository = MemoryLinkRepository()
    LinksApi(repository, MemoryObjectResolver([task, note])).add(task, note)
    links = LinksApi(repository, MemoryObjectResolver([task]))

    for target in (note, missing):
        for operation, args in ((links.add, (task, target)), (links.remove, (task, target)),
                                (links.list_for, (target,))):
            with pytest.raises(LinkTargetNotFoundError, match="^Link target not found$"):
                operation(*args)
    assert links.list_for(task) == LinkPage(())
    assert LinksApi(repository, MemoryObjectResolver([task, note])).list_for(task) == LinkPage((note,))


def test_keyset_pages_use_only_visible_neighbors_and_fill_past_hidden_batches():
    task = ref(ObjectKind.TASK)
    notes = [ref(ObjectKind.NOTE, f"{i:02}") for i in range(12)]
    event = ref(ObjectKind.EVENT)
    repository = MemoryLinkRepository()
    writer = LinksApi(repository, MemoryObjectResolver([task, event, *notes]))
    for target in reversed([event, *notes]):
        writer.add(task, target)
    links = LinksApi(repository, MemoryObjectResolver([task, event, notes[4], notes[7], notes[10]]))

    first = links.list_for(task, kind=ObjectKind.NOTE, limit=2)
    assert first == LinkPage((notes[4], notes[7]), notes[7])
    last = links.list_for(task, kind=ObjectKind.NOTE, limit=2, cursor=first.next_cursor)
    assert last == LinkPage((notes[10],))
    assert links.list_for(task, kind=ObjectKind.NOTE, limit=1, cursor=notes[10]) == LinkPage(())
    assert links.list_for(task, limit=4) == LinkPage((event, notes[4], notes[7], notes[10]))


def test_cursor_remains_valid_after_its_edge_is_removed():
    task = ref(ObjectKind.TASK)
    early, late = ref(ObjectKind.NOTE, "1"), ref(ObjectKind.NOTE, "2")
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([task, early, late]))
    links.add(task, late)
    links.add(task, early)
    first = links.list_for(task, limit=1)
    assert first == LinkPage((early,), early)
    assert links.remove(task, early)
    assert links.list_for(task, limit=1, cursor=first.next_cursor) == LinkPage((late,))


@pytest.mark.parametrize("limit", [0, -1, 101, True, 2.5])
def test_invalid_page_size(limit):
    task = ref(ObjectKind.TASK)
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([task]))
    with pytest.raises(InvalidLinkOperationError, match="page size"):
        links.list_for(task, limit=limit)


def test_cursor_kind_must_match_filter():
    task = ref(ObjectKind.TASK)
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([task]))
    with pytest.raises(InvalidLinkOperationError, match="cursor"):
        links.list_for(task, kind=ObjectKind.EVENT, cursor=ref(ObjectKind.EVENT_SERIES))


def test_cleanup_removes_incident_edges_only_after_object_deletion():
    repository = MemoryLinkRepository()
    core = create_assistant_core()
    note = core.notes.create("Delete me")
    note_ref = ref(ObjectKind.NOTE, note.id)
    task = ref(ObjectKind.TASK)
    series = ref(ObjectKind.EVENT_SERIES)
    links = LinksApi(repository, MemoryObjectResolver([task, series, note_ref]))
    links.add(task, note_ref)
    links.add(note_ref, series)
    links.add(series, task)

    core.notes.delete(note.id, expected_revision=note.revision)
    for _ in range(2):
        repository.delete_for(note_ref)
    assert repository.list_neighbors(note_ref, kind=None, after=None, limit=5) == []
    assert links.list_for(task) == LinkPage((series,))
    assert links.list_for(series) == LinkPage((task,))


def test_link_mutations_leave_task_and_note_snapshots_intact(task_repository):
    note_repository = MemoryNoteRepository()
    core = create_assistant_core(task_repository=task_repository, note_repository=note_repository)
    task = core.tasks.create("Task", "Description")
    note = core.notes.create("Note", "Markdown")
    task_ref, note_ref = ref(ObjectKind.TASK, task.id), ref(ObjectKind.NOTE, note.id)
    configured = create_assistant_core(
        task_repository=task_repository, note_repository=note_repository,
        link_repository=MemoryLinkRepository(), object_resolver=MemoryObjectResolver([task_ref, note_ref]),
    )

    configured.links.add(task_ref, note_ref)
    assert configured.tasks.get(task.id) == task
    assert configured.notes.get(note.id) == note
    configured.links.remove(note_ref, task_ref)
    assert configured.tasks.get(task.id) == task
    assert configured.notes.get(note.id) == note


def test_concurrent_reversed_additions_leave_one_edge():
    task, note = ref(ObjectKind.TASK), ref(ObjectKind.NOTE)
    links = LinksApi(MemoryLinkRepository(), MemoryObjectResolver([task, note]))
    with ThreadPoolExecutor(max_workers=4) as executor:
        pairs = [(task, note), (note, task)] * 10
        results = list(executor.map(lambda pair: links.add(*pair), pairs))
    assert set(results) == {Link(task, note)}
    assert links.list_for(task) == LinkPage((note,))
    assert links.remove(task, note)
    assert not links.remove(note, task)


def test_existing_factory_and_constructor_accept_04_adapters(task_repository):
    class LegacyScheduleRepository:
        def load_schedule(self, start, end):
            return EventSchedule((), (), ())

    core = create_assistant_core(
        task_repository=task_repository, note_repository=MemoryNoteRepository(),
        event_repository=LegacyScheduleRepository(), category_exists={7}.__contains__,
    )
    task = core.tasks.create("Task", category_id=7)
    assert core.tasks.get(task.id) == task
    assert core.notes.create().revision == 1
    day = date(2026, 12, 25)
    assert core.events.schedule(day, day) == []
    assert core.links is None
    assert AssistantCore(core.tasks, notes=core.notes, events=core.events).links is None


@pytest.mark.parametrize("kwargs", [
    {"link_repository": MemoryLinkRepository()}, {"object_resolver": MemoryObjectResolver()},
])
def test_incomplete_configuration_fails_explicitly(kwargs):
    with pytest.raises(ValueError, match="configured together"):
        create_assistant_core(**kwargs)
