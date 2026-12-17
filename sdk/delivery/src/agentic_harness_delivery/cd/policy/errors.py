"""Policy and lifecycle errors raised by governed CD orchestration."""


class AgenticCdError(Exception):
    """Base exception for reusable CD errors."""


class InvalidStateTransition(AgenticCdError):
    """The requested transition is not permitted by the state machine."""


class PromotionPolicyError(AgenticCdError):
    """A request does not satisfy its target environment policy."""


class UncertainDeploymentEffect(AgenticCdError):
    """A provider may have accepted a write whose outcome is unconfirmed.

    Adapters must persist dispatch intent and recovery identity independently.
    This signal prohibits automatic retry and compensation. Its message is
    intentionally fixed; provider payloads and credentials do not become
    promotion evidence.
    """

    def __init__(self) -> None:
        super().__init__("deployment effect requires independent reconciliation")
