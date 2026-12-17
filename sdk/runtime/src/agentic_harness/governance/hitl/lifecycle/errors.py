"""Stable HITL failures for adapters and transport mappings."""


class HitlError(RuntimeError):
    """Base class for expected human-review failures."""


class ReviewNotFound(HitlError):
    """The requested review or referenced record does not exist."""


class ReviewConflict(HitlError):
    """An optimistic version, idempotency, or atomic-commit conflict occurred."""


class ReviewLeaseDenied(HitlError):
    """The requested lease operation is not permitted."""


class ReviewAlreadyResolved(HitlError):
    """A terminal review cannot accept another decision."""


class ReviewCursorExpired(HitlError):
    """A stream/queue cursor is invalid or outside retained history."""
