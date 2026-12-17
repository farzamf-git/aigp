"""Journey/identity-aware inference events without payload leakage."""

from __future__ import annotations

from agentic_harness.execution.inference import (
    GatewayInferenceError,
    InferenceEvidence,
    route_converse,
)


class _Bedrock:
    def converse(self, **_kwargs):
        return {"usage": {"totalTokens": 3}}


def _evidence() -> InferenceEvidence:
    return InferenceEvidence(
        journey_id="jrn_opaque",
        principal_ref="ref_principal",
        authority_ref="ref_authority",
        authority_version=4,
        target_ref="ref_model",
    )


def test_inference_emits_request_outcome_with_only_safe_evidence() -> None:
    events = []
    route_converse(
        {"messages": [{"role": "user", "content": [{"text": "private prompt"}]}]},
        bedrock_client=_Bedrock(),
        model_id="model-ref",
        evidence=_evidence(),
        on_event=lambda event, **fields: events.append((event, fields)),
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    assert events[0][0] == "inference.request"
    assert events[-1] == (
        "inference.outcome",
        {
            "route": "direct",
            "model": "model-ref",
            "status": "success",
            "journey_id": "jrn_opaque",
            "principal_ref": "ref_principal",
            "authority_ref": "ref_authority",
            "authority_version": 4,
            "target_ref": "ref_model",
        },
    )
    assert "private prompt" not in repr(events)


def test_failover_event_never_records_provider_exception_message() -> None:
    events = []

    def fail(_request):
        raise GatewayInferenceError("Authorization: Bearer secret-token")

    route_converse(
        {"messages": []},
        bedrock_client=_Bedrock(),
        model_id="model-ref",
        gateway_invoke=fail,
        evidence=_evidence(),
        on_event=lambda event, **fields: events.append((event, fields)),
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    failover = next(fields for event, fields in events if event == "inference.failover")
    assert failover["error_type"] == "GatewayInferenceError"
    assert failover["from_route"] == "gateway"
    assert failover["to_route"] == "direct"
    assert "secret-token" not in repr(events)
