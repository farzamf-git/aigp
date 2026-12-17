"""Error types exposed by the reusable agentic identity module."""


class IdentityError(RuntimeError):
    """Base class for identity-module failures."""


class AuthenticationError(IdentityError):
    """A caller or workload could not be authenticated."""


class AuthorizationDenied(IdentityError):
    """An authenticated identity is not permitted to perform an action."""

    def __init__(self, reason: str, *, decision_id: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.decision_id = decision_id


class AuditWriteError(IdentityError):
    """Required authorization audit evidence could not be persisted."""


class IdentityConfigurationError(IdentityError):
    """Identity enforcement is enabled but required configuration is missing."""


class PropagationError(IdentityError):
    """A propagated identity reference is malformed or unsafe."""


class AuthorityResolutionError(AuthenticationError, ValueError):
    """A delegated or system authority could not be safely resolved."""
