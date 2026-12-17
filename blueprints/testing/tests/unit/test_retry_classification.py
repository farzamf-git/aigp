"""Focused tests for deterministic provider-neutral failure classification."""

from agentic_harness_testing.contracts import FailureClass
from agentic_harness_testing.retry import classify_failure


class ProviderError(RuntimeError):
    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        }


def test_authorization_failure_is_non_retryable_and_sanitized() -> None:
    failure = classify_failure(
        ProviderError("AccessDeniedException", 403, "api_key=super-secret"),
        owner="identity",
    )

    assert failure.failure_class is FailureClass.AUTHORIZATION
    assert failure.retryable is False
    assert "super-secret" not in failure.summary


def test_throttling_and_network_failures_are_the_only_retryable_classes() -> None:
    throttled = classify_failure(
        ProviderError("ThrottlingException", 429, "slow down"),
        owner="gateway",
    )
    network = classify_failure(TimeoutError("socket timed out"), owner="runtime")
    unknown = classify_failure(RuntimeError("unexpected"), owner="runtime")

    assert throttled.failure_class is FailureClass.THROTTLING
    assert throttled.retryable is True
    assert network.failure_class is FailureClass.TRANSIENT_NETWORK
    assert network.retryable is True
    assert unknown.failure_class is FailureClass.UNKNOWN
    assert unknown.retryable is False


def test_failure_fingerprint_ignores_volatile_request_ids() -> None:
    first = classify_failure(
        ProviderError("ThrottlingException", 429, "request-id: abc-123"),
        owner="gateway",
    )
    second = classify_failure(
        ProviderError("ThrottlingException", 429, "request-id: def-456"),
        owner="gateway",
    )

    assert first.fingerprint == second.fingerprint
