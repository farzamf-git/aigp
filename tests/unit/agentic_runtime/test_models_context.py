from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.execution.runtime.agentcore import (
    RuntimeInvocation,
    RuntimeProtocol,
    RuntimeRef,
    RuntimeSession,
    TraceContext,
    format_baggage,
    journey_id_from_baggage,
    normalize_request_context,
    parse_baggage,
)


def test_runtime_protocols_match_agentcore_values() -> None:
    assert [item.value for item in RuntimeProtocol] == ["HTTP", "MCP", "A2A", "AGUI"]


def test_runtime_id_requires_account_and_session_matches_sdk_minimum() -> None:
    with pytest.raises(ValidationError):
        RuntimeRef(identifier="runtime-id")
    with pytest.raises(ValidationError):
        RuntimeSession(session_id="too-short")

    runtime = RuntimeRef(identifier="runtime-id", account_id="123456789012")
    session = RuntimeSession(session_id="session-" + "x" * 33)
    assert runtime.account_id == "123456789012"
    assert len(session.session_id) >= 33


def test_payload_serialization_is_deterministic() -> None:
    invocation = RuntimeInvocation(payload={"z": 1, "a": "é"})
    assert invocation.payload_bytes() == '{"a":"é","z":1}'.encode()


def test_context_normalization_is_case_insensitive_and_identity_is_opaque() -> None:
    seen = {}

    def resolver(headers, raw):
        seen.update(headers)
        assert raw["session_id"].startswith("session-")
        return {"principal_ref": "opaque"}

    context = normalize_request_context(
        {
            "session_id": "session-" + "0" * 40,
            "request_headers": {
                "TraceParent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
                "BAGGAGE": "application_job_id=job-1",
                "X-Amzn-Bedrock-AgentCore-Runtime-User-Id": "user-ref",
            },
        },
        identity_resolver=resolver,
    )

    assert context.runtime_user_id == "user-ref"
    assert context.trace.trace_parent is not None
    assert context.trace.baggage == "application_job_id=job-1"
    assert context.identity == {"principal_ref": "opaque"}
    assert "traceparent" in seen


def test_baggage_round_trip_and_trace_headers() -> None:
    encoded = format_baggage({"application_job_id": "job 1", "tenant": "a/b"})
    assert encoded == "application_job_id=job%201,tenant=a%2Fb"
    assert parse_baggage(encoded) == {
        "application_job_id": "job 1",
        "tenant": "a/b",
    }
    assert TraceContext(trace_parent="parent", baggage=encoded).propagation_headers() == {
        "traceparent": "parent",
        "baggage": encoded,
    }


def test_canonical_journey_baggage_precedes_legacy_aliases() -> None:
    assert (
        journey_id_from_baggage(
            "application_job_id=old,journey_id=older,agentic.journey_id=current"
        )
        == "current"
    )
