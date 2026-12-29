from contextlib import contextmanager
from copy import deepcopy
from threading import RLock

from assistant_core.application.object_access import check_revision, reconcile_access
from assistant_core.domain.collaboration import AccessPolicy, Invitation, InvitationState, SharedTask
from assistant_core.domain.entities.task import Task
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.shared_objects import LinkedAccessRule, SharedEvent, SharedNote, SharedObject
from assistant_core.exceptions import CollaborationNotFoundError, InvalidCollaborationOperationError
from assistant_core.infrastructure.persistence.memory.memory_link_repository import MemoryLinkRepository
from assistant_core.infrastructure.persistence.memory.memory_groups import MemoryGroupRepository, MemoryObjectGrantRepository
from assistant_core.infrastructure.persistence.memory.memory_object_resolver import MemoryObjectResolver
from assistant_core.ports.collaboration import CollaborationSession, PersonalTaskSnapshot


class MemoryCollaborationStore:
    """One locked store implementing the collaboration ports for examples and tests."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._active: set[str] = set()
        self._tasks: dict[ObjectRef, SharedTask] = {}
        self._policies: dict[ObjectRef, AccessPolicy] = {}
        self._invitations: dict[str, Invitation] = {}
        self._personal: dict[tuple[str, ObjectRef], PersonalTaskSnapshot] = {}
        self._objects: dict[str, set[ObjectRef]] = {}
        self._links: dict[str, MemoryLinkRepository] = {}
        self._groups = MemoryGroupRepository()
        self._grants = MemoryObjectGrantRepository()
        self._revisions: dict[ObjectRef, int] = {}
        self._shared_objects: dict[ObjectRef, SharedObject] = {}
        self._personal_objects: dict[ObjectRef, SharedNote | SharedEvent] = {}
        self._rules: dict[tuple[ObjectRef, ObjectRef], LinkedAccessRule] = {}

    @contextmanager
    def transaction(self, *, write: bool = False):
        with self._lock:
            if write:
                data = deepcopy((self._tasks, self._policies, self._invitations, self._personal, self._objects))
                group_data = deepcopy((self._groups, self._grants, self._revisions))
                object_data = deepcopy((self._shared_objects, self._personal_objects, self._rules, self._active))
                links = {actor: repo.snapshot() for actor, repo in self._links.items()}
            try:
                yield CollaborationSession(self, self, self, self, self, self._groups, self._grants, self,
                                           objects=self, object_promotion=self, linked_access=self)
            except BaseException:
                if write:
                    self._tasks, self._policies, self._invitations, self._personal, self._objects = data
                    self._groups, self._grants, self._revisions = group_data
                    self._shared_objects, self._personal_objects, self._rules, self._active = object_data
                    self._links.clear()
                    for actor, edges in links.items():
                        repo = self.repository_for(actor)
                        for edge in edges:
                            repo.add(edge)
                raise

    def set_active(self, account_id: str, active: bool = True) -> None:
        with self.transaction(write=True) as session:
            if active:
                self._active.add(account_id)
            else:
                self._active.discard(account_id)
            reconcile_access(session)

    def is_active(self, account_id: str) -> bool:
        return account_id in self._active

    def get(self, ref: ObjectRef) -> SharedTask | None:
        return deepcopy(self._tasks.get(ref))

    def list_for(self, actor_id: str) -> list[SharedTask]:
        return [deepcopy(self._tasks[ref]) for ref, policy in self._policies.items()
                if ref in self._tasks and policy.role_of(actor_id) is not None]

    def insert(self, task: SharedTask) -> None:
        # Promotion consumes its own personal identity in the same transaction.
        if task.ref in self._tasks or (not task.promoted and any(ref == task.ref for _, ref in self._personal)):
            raise InvalidCollaborationOperationError("Task identity already exists")
        self._tasks[task.ref] = deepcopy(task)

    def _check(self, ref: ObjectRef, expected_revision: int) -> None:
        if ref not in self._tasks:
            raise CollaborationNotFoundError("Shared task not found")
        check_revision(expected_revision, self._tasks[ref].revision)

    def replace(self, task: SharedTask, *, expected_revision: int) -> None:
        self._check(task.ref, expected_revision)
        self._tasks[task.ref] = deepcopy(task)

    def delete(self, ref: ObjectRef, *, expected_revision: int) -> None:
        self._check(ref, expected_revision)
        del self._tasks[ref]

    def get_policy(self, ref: ObjectRef) -> AccessPolicy | None:
        return self._policies.get(ref)

    def save_policy(self, policy: AccessPolicy) -> None:
        self._policies[policy.ref] = policy

    def delete_policy(self, ref: ObjectRef) -> None:
        self._policies.pop(ref, None)
        self._invitations = {key: item for key, item in self._invitations.items() if item.ref != ref}

    def register_shared_object(self, ref: ObjectRef, owner_id: str) -> None:
        """Register a non-task shared object for testing the generic revision port."""
        with self._lock:
            if (ref.kind == ObjectKind.TASK or ref in self._policies or not self.is_active(owner_id)
                    or any(ref in refs for refs in self._objects.values())):
                raise InvalidCollaborationOperationError("Object cannot be registered as shared")
            self.save_policy(AccessPolicy(ref, owner_id))
            self._revisions[ref] = 1

    def get_object(self, ref: ObjectRef) -> SharedObject | None:
        return deepcopy(self._shared_objects.get(ref))

    def list_objects(self, kind: ObjectKind) -> list[SharedObject]:
        return [deepcopy(value) for ref, value in self._shared_objects.items() if ref.kind == kind]

    def insert_object(self, value: SharedObject) -> None:
        if (value.ref in self._policies or value.ref in self._shared_objects
                or value.ref in self._personal_objects):
            raise InvalidCollaborationOperationError("Object identity already exists")
        self._shared_objects[value.ref] = deepcopy(value)

    def _check_object(self, ref: ObjectRef, revision: int) -> None:
        current = self._shared_objects.get(ref)
        if current is None:
            raise CollaborationNotFoundError("Shared object not found")
        check_revision(revision, current.revision)

    def replace_object(self, value: SharedObject, *, expected_revision: int) -> None:
        self._check_object(value.ref, expected_revision)
        self._shared_objects[value.ref] = deepcopy(value)

    def delete_object(self, ref: ObjectRef, *, expected_revision: int) -> None:
        self._check_object(ref, expected_revision)
        del self._shared_objects[ref]

    def register_personal_snapshot(self, snapshot: SharedNote | SharedEvent) -> None:
        """Seed an owned import candidate, including its legacy reference and revision."""
        with self._lock:
            if snapshot.ref in self._personal_objects or snapshot.ref in self._policies:
                raise InvalidCollaborationOperationError("Object identity already exists")
            self._personal_objects[snapshot.ref] = deepcopy(snapshot)

    def load_personal_object(self, actor_id: str, ref: ObjectRef) -> SharedNote | SharedEvent | None:
        snapshot = self._personal_objects.get(ref)
        return deepcopy(snapshot) if snapshot is not None and snapshot.created_by == actor_id else None

    def finish_object_promotion(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        snapshot = self.load_personal_object(actor_id, ref)
        if snapshot is None:
            raise CollaborationNotFoundError("Personal object not found")
        check_revision(expected_revision, snapshot.revision)
        del self._personal_objects[ref]

    def list_rules(self) -> tuple[LinkedAccessRule, ...]:
        return tuple(self._rules.values())

    def save_rule(self, rule: LinkedAccessRule) -> None:
        self._rules[rule.source, rule.target] = rule

    def delete_rule(self, source: ObjectRef, target: ObjectRef) -> None:
        self._rules.pop((source, target), None)

    def revision_of(self, ref: ObjectRef) -> int | None:
        return self._revisions.get(ref)

    def bump_revision(self, ref: ObjectRef, *, expected_revision: int) -> None:
        revision = self.revision_of(ref)
        if revision is None:
            raise CollaborationNotFoundError("Shared object not found")
        check_revision(expected_revision, revision)
        self._revisions[ref] = revision + 1

    def get_invitation(self, invitation_id: str) -> Invitation | None:
        return self._invitations.get(invitation_id)

    def find_pending(self, ref: ObjectRef, recipient_id: str) -> Invitation | None:
        return next((item for item in self._invitations.values() if item.ref == ref
                     and item.recipient_id == recipient_id and item.state == InvitationState.PENDING), None)

    def invitations_for(self, recipient_id: str) -> list[Invitation]:
        return [item for item in self._invitations.values() if item.recipient_id == recipient_id]

    def save_invitation(self, invitation: Invitation) -> None:
        self._invitations[invitation.id] = invitation

    def register_personal_task(self, actor_id: str, ref: ObjectRef, task: Task, *, revision: int = 1) -> None:
        with self._lock:
            if ref in self._tasks or any(other != actor_id and existing == ref for other, existing in self._personal):
                raise InvalidCollaborationOperationError("Task identity already exists")
            self._personal[actor_id, ref] = PersonalTaskSnapshot(deepcopy(task), revision)

    def load_personal(self, actor_id: str, ref: ObjectRef) -> PersonalTaskSnapshot | None:
        return deepcopy(self._personal.get((actor_id, ref)))

    def finish_promotion(self, actor_id: str, ref: ObjectRef, *, expected_revision: int) -> None:
        snapshot = self._personal.get((actor_id, ref))
        if snapshot is None:
            raise CollaborationNotFoundError("Personal task not found")
        check_revision(expected_revision, snapshot.revision)
        del self._personal[actor_id, ref]

    def register_personal_object(self, actor_id: str, ref: ObjectRef) -> None:
        with self._lock:
            self._objects.setdefault(actor_id, set()).add(ref)

    def repository_for(self, actor_id: str) -> MemoryLinkRepository:
        if actor_id not in self._links:
            self._links[actor_id] = MemoryLinkRepository()
        return self._links[actor_id]

    def personal_resolver_for(self, actor_id: str) -> MemoryObjectResolver:
        refs = {ref for owner, ref in self._personal if owner == actor_id}
        refs.update(ref for ref, snapshot in self._personal_objects.items() if snapshot.created_by == actor_id)
        return MemoryObjectResolver(refs | self._objects.get(actor_id, set()))

    def delete_for(self, ref: ObjectRef, *, actor_id: str | None = None) -> None:
        for owner, repo in self._links.items():
            if actor_id is None or actor_id == owner:
                repo.delete_for(ref)
