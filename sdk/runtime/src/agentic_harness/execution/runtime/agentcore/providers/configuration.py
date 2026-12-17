"""Resolve Config capability selections into provider-neutral runtime targets."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.execution.runtime.agentcore.configuration import RuntimeHostSelectionConfig
from agentic_harness.shared.contracts.execution import (
    RuntimeHostKind,
    RuntimeHostTarget,
    RuntimeRef,
)


def runtime_targets_from_config(
    selections: Mapping[str, RuntimeHostSelectionConfig],
    *,
    agentcore_runtime_arns: Mapping[str, str] | None = None,
    account_id: str | None = None,
) -> dict[str, RuntimeHostTarget]:
    """Resolve selected hosts after deployment/config references are available."""

    targets: dict[str, RuntimeHostTarget] = {}
    runtime_arns = agentcore_runtime_arns or {}
    for name, selection in selections.items():
        runtime_arn = selection.runtime_arn or runtime_arns.get(name)
        runtime = (
            RuntimeRef(identifier=runtime_arn, account_id=account_id)
            if selection.kind is RuntimeHostKind.AGENTCORE and runtime_arn
            else None
        )
        targets[name] = RuntimeHostTarget(
            name=name,
            kind=selection.kind,
            protocol=selection.protocol,
            runtime=runtime,
            function_arn=selection.function_arn,
            endpoint_url=selection.endpoint_url,
            gateway_target_ref=selection.gateway_target_ref,
        )
    return targets
