import pytest

from agentic_harness.shared.identity import IdentityContext, JobIdentity
from agentic_harness.shared.identity.errors import PropagationError
from agentic_harness.shared.identity.propagation import (
    AGENTCORE_WAT_HEADER,
    RUNTIME_AUTHORITY_ID_HEADER,
    RUNTIME_AUTHORITY_VERSION_HEADER,
    RUNTIME_JOB_ID_HEADER,
    RUNTIME_POLICY_SESSION_HEADER,
    identity_from_headers,
    identity_from_payload,
    propagation_headers,
    propagation_payload,
)


def _identity() -> IdentityContext:
    return IdentityContext(
        job=JobIdentity(
            job_id="job-1",
            application_id="app-1",
            authority_id="ra-1",
            authority_version=2,
            policy_session_id="12345678-1234-1234-1234-123456789012",
        )
    )


def test_headers_carry_only_safe_refs_and_policy_session():
    headers = propagation_headers(_identity())
    assert headers[RUNTIME_POLICY_SESSION_HEADER] == ("12345678-1234-1234-1234-123456789012")
    assert headers[RUNTIME_JOB_ID_HEADER] == "job-1"
    assert headers[RUNTIME_AUTHORITY_ID_HEADER] == "ra-1"
    assert headers[RUNTIME_AUTHORITY_VERSION_HEADER] == "2"
    assert AGENTCORE_WAT_HEADER not in {key.lower() for key in headers}
    assert all("principal" not in key.lower() for key in headers)


def test_headers_round_trip_case_insensitively_and_ignore_wat():
    headers = {key.swapcase(): value for key, value in propagation_headers(_identity()).items()}
    headers[AGENTCORE_WAT_HEADER] = "opaque-do-not-touch"
    restored = identity_from_headers(headers)
    assert restored.job == _identity().job


def test_job_header_without_policy_session_fails_closed():
    with pytest.raises(PropagationError, match="policy session"):
        identity_from_headers({RUNTIME_JOB_ID_HEADER: "job-1"})


def test_payload_round_trip_contains_no_user_claims():
    payload = propagation_payload(_identity())
    assert payload["authority_id"] == "ra-1"
    assert "principal" not in payload
    assert identity_from_payload(payload).job == _identity().job
