"""Provider-neutral callable and MCP context-source adapters."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from agentic_harness.shared.context.sources.contracts import (
    ContextProviderKind,
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceQuery,
    TrustedContextScope,
)


class MCPContextClient(Protocol):
    """Minimal transport implemented by a Gateway or direct MCP client."""

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, object],
        *,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        """Invoke one exact tool and return its decoded response."""

        ...


type ContextBatchLoader = Callable[
    [ContextSourceDefinition, ContextSourceQuery, TrustedContextScope, str],
    ContextSourceBatch,
]
type MCPBatchNormalizer = Callable[
    [
        ContextSourceDefinition,
        ContextSourceQuery,
        TrustedContextScope,
        str,
        Mapping[str, Any],
    ],
    ContextSourceBatch,
]
type MCPArgumentBuilder = Callable[
    [ContextSourceDefinition, ContextSourceQuery, TrustedContextScope],
    Mapping[str, object],
]


def _default_mcp_arguments(
    _definition: ContextSourceDefinition,
    request: ContextSourceQuery,
    _scope: TrustedContextScope,
) -> Mapping[str, object]:
    """Build the conventional arguments used by simple query-style MCP tools."""

    return {
        "query": request.query,
        "max_results": request.max_results,
        **({"page_token": request.page_token} if request.page_token else {}),
    }


class CallableContextQuerySource:
    """Adapt a consumer/provider-owned callable to the queryable source port."""

    def __init__(self, loader: ContextBatchLoader) -> None:
        self._loader = loader

    def query(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        *,
        policy_decision_ref: str,
    ) -> ContextSourceBatch:
        return self._loader(definition, request, scope, policy_decision_ref)


class MCPContextQuerySource:
    """Invoke one exact MCP tool and normalize its response through a typed adapter."""

    def __init__(
        self,
        client: MCPContextClient,
        *,
        normalizer: MCPBatchNormalizer,
        argument_builder: MCPArgumentBuilder = _default_mcp_arguments,
    ) -> None:
        self._client = client
        self._normalizer = normalizer
        self._argument_builder = argument_builder

    def query(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
        *,
        policy_decision_ref: str,
    ) -> ContextSourceBatch:
        if definition.provider not in {
            ContextProviderKind.MCP,
            ContextProviderKind.AWS_MCP,
        }:
            raise ValueError("MCP adapter requires an MCP provider definition")
        if definition.tool_name is None:
            raise ValueError("MCP adapter requires an exact tool_name")
        payload = self._client.call_tool(
            definition.tool_name,
            self._argument_builder(definition, request, scope),
            timeout_seconds=definition.timeout_seconds,
        )
        return self._normalizer(
            definition,
            request,
            scope,
            policy_decision_ref,
            payload,
        )


__all__ = [
    "CallableContextQuerySource",
    "ContextBatchLoader",
    "MCPArgumentBuilder",
    "MCPBatchNormalizer",
    "MCPContextClient",
    "MCPContextQuerySource",
]
