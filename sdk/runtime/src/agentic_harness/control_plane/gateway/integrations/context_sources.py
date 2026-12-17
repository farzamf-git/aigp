"""AgentCore Gateway transport and target definitions for context sources."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from agentic_harness.control_plane.gateway.integrations.agentcore_identity import (
    TargetAuthorizationMode,
    TargetIdentityPolicy,
)
from agentic_harness.control_plane.gateway.targets.common import InvocationPolicy
from agentic_harness.control_plane.gateway.targets.mcp.definition import (
    McpTargetDefinition,
    ToolMetadata,
    ToolScopePolicy,
)
from agentic_harness.shared.context.sources import ContextSourceDefinition
from agentic_harness.shared.identity import TOOL_INVOKE_ACTION, IdentityContext

if TYPE_CHECKING:
    from agentic_harness.control_plane.gateway.client import AgenticGatewayClient

type IdentityProvider = Callable[[], IdentityContext | None]
type CorrelationProvider = Callable[[], tuple[str | None, str | None]]


class GatewayMCPContextClient:
    """Invoke an exact MCP context tool through the authenticated Gateway boundary."""

    def __init__(
        self,
        client: AgenticGatewayClient,
        *,
        target_definition: McpTargetDefinition,
        identity_provider: IdentityProvider,
        correlation_provider: CorrelationProvider | None = None,
    ) -> None:
        self._client = client
        self._definition = target_definition
        self._identity_provider = identity_provider
        self._correlation_provider = correlation_provider

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, object],
        *,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        del timeout_seconds  # Transport timeout is configured by the Gateway client.
        journey_id = None
        application_job_id = None
        if self._correlation_provider is not None:
            journey_id, application_job_id = self._correlation_provider()
        return self._client.call_tool(
            tool_name,
            dict(arguments),
            definition=self._definition,
            identity=self._identity_provider(),
            journey_id=journey_id,
            application_job_id=application_job_id,
        )


def context_source_target_definition(
    definition: ContextSourceDefinition,
    *,
    target_name: str,
    task_tags: tuple[str, ...] = ("context-acquisition",),
    capability_tags: tuple[str, ...] = ("read-only-reference",),
) -> McpTargetDefinition:
    """Build an exact, read-only target definition from one source contract."""

    if definition.tool_name is None:
        raise ValueError("Gateway MCP context sources require an exact tool_name")
    if definition.operational_access:
        capability_tags = tuple(dict.fromkeys((*capability_tags, "aws-operational-read")))
    return McpTargetDefinition(
        name=target_name,
        tool_names=(definition.tool_name,),
        tool_metadata=(
            ToolMetadata(
                name=definition.tool_name,
                task_tags=task_tags,
                capability_tags=capability_tags,
            ),
        ),
        tool_scope=ToolScopePolicy(warning_limit=5, hard_limit=10),
        identity=TargetIdentityPolicy(
            authorization_mode=(
                TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
            ),
            action=TOOL_INVOKE_ACTION,
            resource_type="ContextSource",
            require_identity=True,
            require_job_authority=True,
        ),
        invocation=InvocationPolicy(
            side_effecting=False,
            idempotent=True,
        ),
    )


__all__ = ["GatewayMCPContextClient", "context_source_target_definition"]
