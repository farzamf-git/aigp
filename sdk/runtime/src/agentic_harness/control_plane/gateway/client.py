"""High-level reusable client composing MCP, runtime, and inference transports."""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from typing import Any

from agentic_harness.control_plane.gateway.integrations.agentcore_identity import (
    IdentityProvider,
    RequestSigner,
    TargetIdentityPolicy,
)
from agentic_harness.control_plane.gateway.observability.telemetry import GatewayEvidenceSink
from agentic_harness.control_plane.gateway.targets.inference.client import converse_via_gateway
from agentic_harness.control_plane.gateway.targets.inference.definition import (
    InferenceTargetDefinition,
)
from agentic_harness.control_plane.gateway.targets.mcp.client import (
    call_tool_sigv4,
    list_tools_sigv4,
    resolve_advertised_tool_name,
)
from agentic_harness.control_plane.gateway.targets.mcp.definition import McpTargetDefinition
from agentic_harness.control_plane.gateway.targets.mcp.scoping import (
    ToolAuthorizationPredicate,
    ToolSelectionEvidenceHook,
)
from agentic_harness.control_plane.gateway.targets.runtime.client import invoke_runtime_via_gateway
from agentic_harness.control_plane.gateway.targets.runtime.definition import RuntimeTargetDefinition
from agentic_harness.control_plane.gateway.transport.http import HttpTransport
from agentic_harness.shared.identity import TOOL_LIST_ACTION, IdentityContext, IdentityService
from agentic_harness.shared.observability import Instrumentation


class AgenticGatewayClient:
    """One configured gateway endpoint with shared identity and telemetry seams."""

    def __init__(
        self,
        gateway_url: str,
        region: str,
        *,
        identity_service: IdentityService | None = None,
        identity_provider: IdentityProvider | None = None,
        signer: RequestSigner | None = None,
        transport: HttpTransport | None = None,
        instrumentation: Instrumentation | None = None,
        evidence_sink: GatewayEvidenceSink | None = None,
    ) -> None:
        HttpTransport.require_https(gateway_url)
        self.gateway_url = gateway_url
        self.region = region
        self.identity_service = identity_service
        self.identity_provider = identity_provider
        self.signer = signer
        self.transport = transport
        self.instrumentation = instrumentation
        self.evidence_sink = evidence_sink

    def list_tools(
        self,
        *,
        definition: McpTargetDefinition | None = None,
        identity: IdentityContext | None = None,
        journey_id: str | None = None,
        application_job_id: str | None = None,
        task_tags: Collection[str] = (),
        capability_tags: Collection[str] = (),
        tool_authorizer: ToolAuthorizationPredicate | None = None,
        tool_selection_evidence_hook: ToolSelectionEvidenceHook | None = None,
    ) -> list[str]:
        return list_tools_sigv4(
            self.gateway_url,
            self.region,
            target_definition=definition,
            identity_service=self.identity_service,
            identity=identity,
            identity_provider=self.identity_provider,
            journey_id=journey_id,
            application_job_id=application_job_id,
            signer=self.signer,
            transport=self.transport,
            instrumentation=self.instrumentation,
            evidence_sink=self.evidence_sink,
            task_tags=task_tags,
            capability_tags=capability_tags,
            tool_authorizer=tool_authorizer,
            tool_selection_evidence_hook=tool_selection_evidence_hook,
        )

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        definition: McpTargetDefinition | None = None,
        identity: IdentityContext | None = None,
        journey_id: str | None = None,
        application_job_id: str | None = None,
    ) -> dict[str, Any]:
        return call_tool_sigv4(
            self.gateway_url,
            tool_name,
            arguments,
            self.region,
            target_definition=definition,
            identity_service=self.identity_service,
            identity=identity,
            identity_provider=self.identity_provider,
            journey_id=journey_id,
            application_job_id=application_job_id,
            signer=self.signer,
            transport=self.transport,
            instrumentation=self.instrumentation,
            evidence_sink=self.evidence_sink,
        )

    def call_discovered_tool(
        self,
        logical_tool_name: str,
        arguments: dict[str, Any],
        *,
        definition: McpTargetDefinition | None = None,
        identity: IdentityContext | None = None,
        journey_id: str | None = None,
        application_job_id: str | None = None,
        task_tags: Collection[str] = (),
        capability_tags: Collection[str] = (),
        tool_authorizer: ToolAuthorizationPredicate | None = None,
        tool_selection_evidence_hook: ToolSelectionEvidenceHook | None = None,
    ) -> dict[str, Any]:
        """Discover and invoke the exact advertised name for a logical MCP tool.

        Discovery is performed for every call because ``tools/list`` may be
        identity-filtered. Both discovery and invocation retain their normal
        authorization, observability, correlation, and SigV4 boundaries.
        """

        scope_requested = (
            (definition is not None and definition.tool_scope is not None)
            or bool(task_tags)
            or bool(capability_tags)
            or tool_authorizer is not None
        )
        list_definition = None
        if definition is not None and scope_requested:
            list_definition = definition.model_copy(
                update={
                    # MCP tools/list is a read of the Gateway's identity-filtered
                    # catalog, not an invocation of the eventual target. Keep its
                    # canonical authorization resource stable while retaining the
                    # requested target's metadata and task/capability scope.
                    "name": "gateway-tools",
                    "identity": TargetIdentityPolicy(
                        authorization_mode=definition.identity.authorization_mode,
                        action=TOOL_LIST_ACTION,
                        resource_type="Gateway",
                        require_identity=definition.identity.require_identity,
                        require_job_authority=definition.identity.require_job_authority,
                        propagate_job_identity=definition.identity.propagate_job_identity,
                    ),
                }
            )
        advertised = self.list_tools(
            definition=list_definition,
            identity=identity,
            journey_id=journey_id,
            application_job_id=application_job_id,
            task_tags=task_tags,
            capability_tags=capability_tags,
            tool_authorizer=tool_authorizer,
            tool_selection_evidence_hook=tool_selection_evidence_hook,
        )
        exact_name = resolve_advertised_tool_name(logical_tool_name, advertised)
        call_kwargs = {
            "definition": definition,
            "identity": identity,
            "application_job_id": application_job_id,
        }
        if journey_id is not None:
            call_kwargs["journey_id"] = journey_id
        return self.call_tool(exact_name, arguments, **call_kwargs)

    async def call_discovered_tool_async(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Non-blocking adapter for discovery followed by MCP invocation."""

        return await asyncio.to_thread(self.call_discovered_tool, *args, **kwargs)

    async def call_tool_async(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Non-blocking adapter for async agent frameworks."""

        return await asyncio.to_thread(self.call_tool, *args, **kwargs)

    def invoke_runtime(
        self,
        target_name: str,
        payload: dict[str, Any],
        *,
        definition: RuntimeTargetDefinition | None = None,
        identity: IdentityContext | None = None,
        session_id: str | None = None,
        journey_id: str | None = None,
        application_job_id: str | None = None,
    ) -> dict[str, Any]:
        return invoke_runtime_via_gateway(
            self.gateway_url,
            target_name,
            payload,
            self.region,
            target_definition=definition,
            identity_service=self.identity_service,
            identity=identity,
            identity_provider=self.identity_provider,
            session_id=session_id,
            journey_id=journey_id,
            application_job_id=application_job_id,
            signer=self.signer,
            transport=self.transport,
            instrumentation=self.instrumentation,
            evidence_sink=self.evidence_sink,
        )

    def converse(
        self,
        kwargs: dict[str, Any],
        *,
        definition: InferenceTargetDefinition | None = None,
        identity: IdentityContext | None = None,
        target_prefix: str | None = None,
        journey_id: str | None = None,
        application_job_id: str | None = None,
    ) -> dict[str, Any]:
        return converse_via_gateway(
            self.gateway_url,
            kwargs,
            self.region,
            target_definition=definition,
            identity_service=self.identity_service,
            identity=identity,
            identity_provider=self.identity_provider,
            target_prefix=target_prefix,
            journey_id=journey_id,
            application_job_id=application_job_id,
            signer=self.signer,
            transport=self.transport,
            instrumentation=self.instrumentation,
            evidence_sink=self.evidence_sink,
        )
