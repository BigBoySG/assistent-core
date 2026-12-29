from collections.abc import Collection
from dataclasses import replace

from assistant_core.application.api.collaboration_api import CollaborationApi
from assistant_core.application.api.shared_tasks_api import SharedTasksApi
from assistant_core.application.object_access import check_revision, reconcile_access, require_policy, revision_of
from assistant_core.application.shared_content import personal_snapshot, promote_object
from assistant_core.domain.collaboration import Permission, Role, SharedTask, strongest_role, weakest_role
from assistant_core.domain.links import ObjectKind, ObjectRef
from assistant_core.domain.shared_objects import LinkedAccessPreview, LinkedAccessRule, LinkedAccessTarget, SharedNote
from assistant_core.exceptions import (
    AccessPreviewConflictError, CollaborationNotFoundError, InvalidCollaborationOperationError,
)
from assistant_core.ports.collaboration import PersonalTaskSnapshot


_KINDS = frozenset({ObjectKind.TASK, ObjectKind.NOTE, ObjectKind.EVENT, ObjectKind.EVENT_SERIES})


class LinkedAccessApi:
    def __init__(self, store):
        self._store = store

    def preview(self, actor_id: str, source: ObjectRef, *, targets: Collection[ObjectRef] | None = None,
                role: Role = Role.VIEWER,
                include_calendar: bool = False) -> LinkedAccessPreview:
        """None selects all eligible direct neighbors. An empty selection grants nothing."""
        with self._store.transaction() as session:
            return self._preview(session, actor_id, source, targets, role, include_calendar)

    def apply(self, actor_id: str, preview: LinkedAccessPreview, *,
              confirm_promotion: bool = False) -> tuple[LinkedAccessRule, ...]:
        with self._store.transaction(write=True) as session:
            selected = None if preview.all_targets else tuple(item.ref for item in preview.targets)
            try:
                current = self._preview(session, actor_id, preview.source, selected, preview.role,
                                        preview.include_calendar)
            except CollaborationNotFoundError as error:
                raise AccessPreviewConflictError("A confirmed object is no longer available") from error
            if current != preview:
                raise AccessPreviewConflictError("Linked access preview changed")
            if any(item.personal and item.recipients for item in current.targets) and confirm_promotion is not True:
                raise InvalidCollaborationOperationError("Confirm promotion of the selected personal objects")
            result = []
            affected = set()
            repository = session.linked_access
            previous = {(item.source, item.target): item for item in repository.list_rules()}
            for item in current.targets:
                if not item.recipients:
                    continue
                if item.personal:
                    self._promote(session, actor_id, item)
                old = previous.get((current.source, item.ref))
                rule = LinkedAccessRule(current.source, item.ref, actor_id, item.recipients, current.include_calendar,
                                        revision=old.revision if old is not None else 1)
                if old != rule:
                    if old is not None:
                        rule = replace(rule, revision=old.revision + 1)
                    repository.save_rule(rule)
                    affected.add(item.ref)
                result.append(rule)
            if affected:
                reconcile_access(session, affected=affected)
            return tuple(result)

    def list_for(self, actor_id: str, target: ObjectRef) -> tuple[LinkedAccessRule, ...]:
        with self._store.transaction() as session:
            require_policy(session, actor_id, target, Permission.MANAGE)
            return tuple(sorted((rule for rule in self._repository(session).list_rules()
                                 if rule.target == target), key=lambda rule: rule.source))

    def list_targets(self, actor_id: str, source: ObjectRef) -> tuple[ObjectRef, ...]:
        """Return approved targets visible to this participant of the source."""
        with self._store.transaction() as session:
            owner = require_policy(session, actor_id, source, Permission.VIEW).owner_id
            result = []
            for rule in self._repository(session).list_rules():
                if rule.source != source or (actor_id != owner and actor_id not in dict(rule.recipients)):
                    continue
                policy = session.collaboration.get_policy(rule.target)
                if policy is not None and policy.allows(actor_id, Permission.VIEW):
                    result.append(rule.target)
            return tuple(sorted(result))

    def revoke(self, actor_id: str, source: ObjectRef, target: ObjectRef, *, expected_revision: int,
               account_id: str | None = None) -> bool:
        with self._store.transaction(write=True) as session:
            require_policy(session, actor_id, target, Permission.MANAGE)
            check_revision(expected_revision, revision_of(session, target))
            repository = self._repository(session)
            rule = next((item for item in repository.list_rules()
                         if item.source == source and item.target == target), None)
            if rule is None:
                return False
            remaining = () if account_id is None else tuple(
                item for item in rule.recipients if item[0] != account_id
            )
            if remaining == rule.recipients:
                return False
            if remaining:
                repository.save_rule(replace(rule, recipients=remaining, revision=rule.revision + 1))
            else:
                repository.delete_rule(source, target)
            reconcile_access(session, affected=(target,))
            return True

    @staticmethod
    def _repository(session):
        if session.linked_access is None:
            raise InvalidCollaborationOperationError("Linked access storage is unavailable")
        return session.linked_access

    def _preview(self, session, actor_id, source, targets, role, include_calendar):
        policy = require_policy(session, actor_id, source, Permission.MANAGE)
        if (source.kind not in _KINDS or not isinstance(role, Role) or role == Role.OWNER
                or type(include_calendar) is not bool):
            raise InvalidCollaborationOperationError("Linked access requires a planner object and a member role")
        rules = self._repository(session).list_rules()
        source_revision = revision_of(session, source)
        audience = tuple((account, capped) for account, _ in policy.effective_members
                         if session.accounts.is_active(account)
                         and (capped := weakest_role(role, policy.base_role_of(
                             account, include_calendar=include_calendar
                         ))) is not None)
        if targets is not None and (
            not isinstance(targets, Collection) or isinstance(targets, (str, bytes))
            or not all(isinstance(item, ObjectRef) for item in targets)
        ):
            raise InvalidCollaborationOperationError("Select object references")
        selected = None if targets is None else set(targets)
        references = self._neighbors(session, actor_id, source) if selected is None or selected else ()
        results = []
        for ref in references:
            if ref.kind not in _KINDS or (selected is not None and ref not in selected):
                continue
            value, target_policy = self._eligible(session, actor_id, ref)
            if value is None:
                continue
            revision = revision_of(session, ref) if target_policy is not None else value.revision
            before, after = self._effective(ref, source, audience, target_policy, rules)
            results.append(LinkedAccessTarget(ref, revision, target_policy is None, audience,
                                              self._title(value), before, after))
        if selected is not None and selected != {item.ref for item in results}:
            raise CollaborationNotFoundError("Selected linked object is unavailable")
        return LinkedAccessPreview(source, source_revision, tuple(results), role, selected is None, include_calendar)

    @staticmethod
    def _neighbors(session, actor_id, source):
        links = CollaborationApi._links(session, actor_id)
        cursor = None
        while True:
            page = links.list_for(source, limit=100, cursor=cursor)
            yield from page.items
            if page.next_cursor is None:
                break
            cursor = page.next_cursor

    @staticmethod
    def _eligible(session, actor_id, ref):
        policy = session.collaboration.get_policy(ref)
        if policy is not None:
            if policy.owner_id != actor_id:
                return None, None
            if ref.kind == ObjectKind.TASK:
                return session.tasks.get(ref), policy
            value = session.objects.get_object(ref) if session.objects is not None else None
            return value, policy
        if ref.kind == ObjectKind.TASK:
            snapshot = session.promotion.load_personal(actor_id, ref) if session.promotion is not None else None
            return snapshot, None
        return personal_snapshot(session, actor_id, ref), None

    @staticmethod
    def _title(value):
        if isinstance(value, (SharedTask, PersonalTaskSnapshot)):
            return value.task.title
        if isinstance(value, SharedNote):
            return value.note.title
        rows = (*value.schedule.standalone, *value.schedule.segments)
        return min(rows, key=lambda row: (row.first_day or row.day, row.id)).title if rows else ""

    @staticmethod
    def _effective(target, source, audience, policy, rules):
        if policy is None:
            return (), audience
        accounts = dict(audience)
        before = tuple((account, role) for account in accounts if (role := policy.role_of(account)) is not None)
        other = {}
        for rule in rules:
            if rule.target == target and rule.source != source:
                for account, role in rule.recipients:
                    other[account] = strongest_role(role, other.get(account))
        after = tuple((account, strongest_role(ceiling, strongest_role(policy.base_role_of(account),
                                                                      other.get(account))))
                      for account, ceiling in audience)
        return before, after

    @staticmethod
    def _promote(session, actor_id, item):
        if item.ref.kind != ObjectKind.TASK:
            promote_object(session, actor_id, item.ref, item.revision)
            return
        snapshot = session.promotion.load_personal(actor_id, item.ref)
        check_revision(item.revision, snapshot.revision)
        task = SharedTask(item.ref, replace(snapshot.task, category_id=None), actor_id,
                          revision=snapshot.revision + 1, promoted=True)
        SharedTasksApi._insert(session, task)
        session.promotion.finish_promotion(actor_id, item.ref, expected_revision=item.revision)
