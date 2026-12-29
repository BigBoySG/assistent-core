from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

from assistant_core.domain.categories import validate_task_category
from assistant_core.domain.collaboration import AccessPolicy, Assignment, Permission, SharedTask
from assistant_core.domain.entities.task import Task
from assistant_core.domain.enums import TaskStatus
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.task_query import TaskQuery
from assistant_core.exceptions import (
    CollaborationForbiddenError, CollaborationNotFoundError, InvalidCollaborationOperationError,
    SharedTaskRevisionConflictError,
)
from assistant_core.ports.collaboration import CollaborationSession, CollaborationStore


def require_active(session: CollaborationSession, actor_id: str) -> None:
    if not session.accounts.is_active(actor_id):
        raise CollaborationForbiddenError("Planner access is unavailable")


def require_policy(session: CollaborationSession, actor_id: str, ref: ObjectRef,
                   permission: Permission) -> AccessPolicy:
    require_active(session, actor_id)
    policy = session.collaboration.get_policy(ref)
    if policy is None or policy.role_of(actor_id) is None:
        raise CollaborationNotFoundError("Shared object not found")
    if not policy.allows(actor_id, permission):
        raise CollaborationForbiddenError("Insufficient role")
    return policy


def require_task(session: CollaborationSession, ref: ObjectRef) -> SharedTask:
    task = session.tasks.get(ref)
    if task is None:
        raise CollaborationNotFoundError("Shared task not found")
    return task


def check_revision(expected: int, actual: int) -> None:
    if type(expected) is not int or expected < 1:
        raise InvalidCollaborationOperationError("Expected revision must be a positive integer")
    if expected != actual:
        raise SharedTaskRevisionConflictError(expected, actual)


def save_policy_change(session: CollaborationSession, task: SharedTask,
                       before: AccessPolicy, after: AccessPolicy) -> AccessPolicy:
    if after != before:
        session.tasks.replace(replace(task, revision=task.revision + 1), expected_revision=task.revision)
        session.collaboration.save_policy(after)
    return after


@dataclass(frozen=True, slots=True)
class SharedTaskPage:
    items: tuple[SharedTask, ...]
    next_cursor: ObjectRef | None = None


_FIELDS = {"title": "rename", "description": "change_description", "priority": "change_priority",
           "due_date": "change_due_date", "category_id": "change_category"}
_STATUS_ACTIONS = {TaskStatus.ACTIVE: "reopen", TaskStatus.DONE: "complete", TaskStatus.CANCELLED: "cancel"}


class SharedTasksApi:
    def __init__(self, store: CollaborationStore, *,
                 category_exists: Callable[[int], bool] | None = None) -> None:
        self._store = store
        self._category_exists = category_exists

    @staticmethod
    def _insert(session: CollaborationSession, task: SharedTask) -> SharedTask:
        session.tasks.insert(task)
        session.collaboration.save_policy(AccessPolicy(
            task.ref, task.created_by, assignments=frozenset({Assignment(task.created_by)}),
        ))
        return task

    def create(self, actor_id: str, draft: Task, *, scope_id: str) -> SharedTask:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            validate_task_category(draft.category_id, self._category_exists)
            return self._insert(session, SharedTask(ObjectRef(scope_id, ObjectKind.TASK, draft.id),
                                                    replace(draft), actor_id))

    def get(self, actor_id: str, ref: ObjectRef) -> SharedTask:
        with self._store.transaction() as session:
            require_policy(session, actor_id, ref, Permission.VIEW)
            return require_task(session, ref)

    def list_for(self, actor_id: str, query: TaskQuery | None = None, *,
                 limit: int = 50, cursor: ObjectRef | None = None) -> SharedTaskPage:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidCollaborationOperationError("Page size must be from 1 to 100")
        with self._store.transaction() as session:
            require_active(session, actor_id)
            candidates = []
            for item in session.tasks.list_for(actor_id):
                policy = session.collaboration.get_policy(item.ref)
                if policy is not None and policy.allows(actor_id, Permission.VIEW):
                    candidates.append(item)
            candidates.sort(key=lambda item: item.ref)
            by_task = {id(item.task): item for item in candidates}
            ordered = [by_task[id(task)] for task in (query or TaskQuery()).select(item.task for item in candidates)]
            if cursor is not None:
                index = next((i for i, item in enumerate(ordered) if item.ref == cursor), None)
                if index is None:
                    raise InvalidCollaborationOperationError("Cursor unavailable, restart pagination")
                ordered = ordered[index + 1:]
            return SharedTaskPage(tuple(ordered[:limit]), ordered[limit - 1].ref if len(ordered) > limit else None)

    def update(self, actor_id: str, ref: ObjectRef, patch: Mapping[str, object], *,
               expected_revision: int) -> SharedTask:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.EDIT)
            current = require_task(session, ref)
            check_revision(expected_revision, current.revision)
            if patch.keys() - _FIELDS.keys():
                raise InvalidCollaborationOperationError("Unsupported task field")
            task = replace(current.task)
            for field, value in patch.items():
                if field == "category_id":
                    validate_task_category(value, self._category_exists)
                getattr(task, _FIELDS[field])(value)
            return self._save_task(session, current, task)

    def change_status(self, actor_id: str, ref: ObjectRef, status: TaskStatus, *,
                      expected_revision: int) -> SharedTask:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.EDIT)
            current = require_task(session, ref)
            check_revision(expected_revision, current.revision)
            if not isinstance(status, TaskStatus):
                raise InvalidCollaborationOperationError("Invalid task status")
            if status == current.task.status:
                return current
            task = replace(current.task)
            getattr(task, _STATUS_ACTIONS[status])()
            return self._save_task(session, current, task)

    @staticmethod
    def _save_task(session: CollaborationSession, current: SharedTask, task: Task) -> SharedTask:
        if replace(task, updated_at=current.task.updated_at) == current.task:
            return current
        updated = replace(current, task=task, revision=current.revision + 1)
        session.tasks.replace(updated, expected_revision=current.revision)
        return updated

    def set_assignees(self, actor_id: str, ref: ObjectRef, account_ids: Collection[str], *,
                      expected_revision: int) -> AccessPolicy:
        with self._store.transaction(write=True) as session:
            policy = require_policy(session, actor_id, ref, Permission.MANAGE)
            task = require_task(session, ref)
            check_revision(expected_revision, task.revision)
            if any(not session.accounts.is_active(account_id) for account_id in account_ids):
                raise InvalidCollaborationOperationError("Assignees must have planner access")
            after = replace(policy, assignments=frozenset(Assignment(account_id) for account_id in account_ids))
            return save_policy_change(session, task, policy, after)

    def delete(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, ref, Permission.DELETE)
            task = require_task(session, ref)
            check_revision(expected_revision, task.revision)
            if session.private_links is not None:
                session.private_links.delete_for(ref)
            if session.grants is not None:
                for grant in session.grants.grants_for_object(ref):
                    session.grants.delete_grant(ref, grant.membership_id)
            session.collaboration.delete_policy(ref)
            session.tasks.delete(ref, expected_revision=expected_revision)

    def promote(self, actor_id: str, ref: ObjectRef, *, expected_revision: int,
                shared_category_id: int | None = None) -> SharedTask:
        with self._store.transaction(write=True) as session:
            require_active(session, actor_id)
            existing = session.tasks.get(ref)
            if existing is not None:
                require_policy(session, actor_id, ref, Permission.VIEW)
                if existing.promoted and existing.created_by == actor_id:
                    return existing
                raise InvalidCollaborationOperationError("Task is already shared")
            if session.promotion is None:
                raise InvalidCollaborationOperationError("Task promotion is unavailable")
            personal = session.promotion.load_personal(actor_id, ref)
            if personal is None:
                raise CollaborationNotFoundError("Personal task not found")
            check_revision(expected_revision, personal.revision)
            validate_task_category(shared_category_id, self._category_exists)
            task = replace(personal.task, category_id=shared_category_id)
            shared = self._insert(session, SharedTask(ref, task, actor_id, promoted=True))
            session.promotion.finish_promotion(actor_id, ref, expected_revision=expected_revision)
            return shared
