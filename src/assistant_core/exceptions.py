class AssistantCoreError(Exception):
    """Base exception for assistant core."""


class TaskNotFoundError(AssistantCoreError):
    """Raised when task is not found."""


class InvalidTaskOperationError(AssistantCoreError):
    """Raised when task operation is not allowed."""


class InvalidNoteOperationError(AssistantCoreError):
    """Raised when a note operation has invalid input."""


class NoteNotFoundError(AssistantCoreError):
    """Raised when the requested note does not exist."""


class NoteRevisionConflictError(AssistantCoreError):
    """Raised when a write targets a stale note revision."""

    def __init__(self, note_id: str, expected_revision: int, actual_revision: int) -> None:
        self.note_id = note_id
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision
        super().__init__(f"Note {note_id}: expected revision {expected_revision}, found {actual_revision}")


class InvalidLinkOperationError(AssistantCoreError):
    """Raised for an invalid reference, link pair or page request."""


class LinkTargetNotFoundError(AssistantCoreError):
    """Raised when a link endpoint is absent or unavailable to the caller."""


class CollaborationError(AssistantCoreError):
    """Base exception for shared-object operations."""


class CollaborationNotFoundError(CollaborationError):
    """The object or invitation is absent or invisible to the caller."""


class CollaborationForbiddenError(CollaborationError):
    """The caller cannot perform the operation."""


class InvalidCollaborationOperationError(CollaborationError):
    """The requested change violates a collaboration rule."""


class GroupRevisionConflictError(CollaborationError):
    def __init__(self, expected_revision: int, actual_revision: int) -> None:
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision
        super().__init__(f"Expected group or invitation revision {expected_revision}, found {actual_revision}")


class SharedTaskRevisionConflictError(CollaborationError):
    def __init__(self, expected_revision: int, actual_revision: int) -> None:
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision
        super().__init__(f"Expected revision {expected_revision}, found {actual_revision}")


class AccessPreviewConflictError(CollaborationError):
    """The confirmed set of objects, recipients or permissions is stale."""
