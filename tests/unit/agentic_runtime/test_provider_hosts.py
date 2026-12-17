"""Provider-neutral Runtime capability host-selection tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.execution.runtime.agentcore import (
    LocalHostAdapter,
    RuntimeHostDispatcher,
    RuntimeHostSelectionConfig,
    runtime_targets_from_config,
)
from agentic_harness.shared.contracts import (
    RuntimeHostKind,
    RuntimeHostTarget,
    RuntimeInvocation,
    RuntimeResponse,
)


def test_runtime_target_requires_provider_specific_binding() -> None:
    with pytest.raises(ValidationError, match="missing its required binding"):
        RuntimeHostTarget(name="agent", kind=RuntimeHostKind.LAMBDA)


@pytest.mark.asyncio
async def test_dispatcher_authorizes_and_observes_selected_host() -> None:
    calls = []
    target = RuntimeHostTarget(name="local-agent", kind=RuntimeHostKind.LOCAL)
    dispatcher = RuntimeHostDispatcher(
        {
            RuntimeHostKind.LOCAL: LocalHostAdapter(
                lambda invocation: RuntimeResponse(
                    body=invocation.payload_bytes(),
                    content_type="application/json",
                )
            )
        },
        authority=lambda selected, invocation: calls.append(
            ("authorize", selected.name, invocation.payload)
        ),
        evidence=lambda event, attributes: calls.append((event, dict(attributes))),
    )

    result = await dispatcher.ainvoke(target, RuntimeInvocation(payload={"ok": True}))

    assert result.json() == {"ok": True}
    assert calls[0][0] == "authorize"
    assert [item[0] for item in calls[1:]] == [
        "runtime.dispatch.accepted",
        "runtime.dispatch.completed",
    ]


def test_consumer_style_agentcore_hosts_resolve_after_deployment() -> None:
    targets = runtime_targets_from_config(
        {"supervisor": RuntimeHostSelectionConfig(kind="agentcore")},
        agentcore_runtime_arns={
            "supervisor": (
                "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/app_supervisor-0123456789"
            )
        },
    )

    assert targets["supervisor"].kind is RuntimeHostKind.AGENTCORE
    assert targets["supervisor"].runtime is not None
