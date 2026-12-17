from __future__ import annotations

from agentic_harness.execution.runtime.agentcore import (
    AgentCoreRuntimeHost,
    AgentCoreRuntimeInvoker,
    RuntimeInvocation,
    RuntimeRef,
    normalize_request_context,
)
from agentic_harness.execution.runtime.agentcore.testing import FakeAgentCoreDataClient


def test_runtime_context_prefers_journey_id_and_preserves_legacy_alias() -> None:
    context = normalize_request_context(
        headers={"baggage": ("agentic.journey_id=jrn-1,journey_id=stale,application_job_id=stale")},
        journey_resolver=lambda journey_id, _headers, _raw: {"id": journey_id},
    )

    assert context.journey_id == "jrn-1"
    assert context.application_job_id == "jrn-1"
    assert context.journey == {"id": "jrn-1"}


def test_malformed_baggage_is_not_trusted_as_journey_context() -> None:
    context = normalize_request_context(headers={"baggage": "not-a-pair"})

    assert context.journey_id is None
    assert context.application_job_id is None


async def test_runtime_host_emits_optional_bounded_lifecycle_evidence() -> None:
    events = []
    host = AgentCoreRuntimeHost(
        lambda invocation, _context: {"journey": invocation.journey_id},
        evidence_emitter=lambda event, context, attributes: events.append(
            (event, context.journey_id, attributes)
        ),
    )

    result = await host.handle(
        {"message": "hello"},
        {"request_headers": {"baggage": "application_job_id=legacy-job"}},
    )

    assert result == {"journey": "legacy-job"}
    assert [event for event, _, _ in events] == [
        "runtime.request.accepted",
        "runtime.request.completed",
    ]


def test_runtime_invoker_propagates_canonical_and_legacy_journey_baggage() -> None:
    client = FakeAgentCoreDataClient(
        [{"contentType": "application/json", "response": b'{"ok":true}'}]
    )
    invoker = AgentCoreRuntimeInvoker(client=client)
    invoker.invoke(
        RuntimeInvocation(
            runtime=RuntimeRef(
                identifier=("arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/example")
            ),
            payload={"ok": True},
            journey_id="jrn-1",
        )
    )

    assert client.invocations[0]["baggage"] == (
        "agentic.journey_id=jrn-1,application_job_id=jrn-1,journey_id=jrn-1"
    )
