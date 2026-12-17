"""Ownership and optional-integration checks for the Runtime capability."""

from __future__ import annotations

import agentic_harness.execution.runtime as runtime_namespace
from agentic_harness.execution.runtime.agentcore.configuration import BaseAgentCoreRuntimeConfig
from agentic_harness.execution.runtime.agentcore.context import normalize_request_context
from agentic_harness.execution.runtime.agentcore.hosting import AgentCoreRuntimeHost, RuntimeControl
from agentic_harness.execution.runtime.agentcore.invocation import AgentCoreRuntimeInvoker
from agentic_harness.execution.runtime.agentcore.specification import RuntimeSpec
from agentic_harness.execution.runtime.agentcore.testing import FakeAgentCoreApp
from agentic_harness.shared.contracts.execution import RuntimeInvocation


def test_canonical_ownership_imports_are_public() -> None:
    assert RuntimeInvocation(payload={}).payload == {}
    assert normalize_request_context().headers == {}
    assert AgentCoreRuntimeHost is not None
    assert AgentCoreRuntimeInvoker is not None
    assert RuntimeControl is not None
    assert RuntimeSpec is not None
    assert BaseAgentCoreRuntimeConfig().execution == "local"
    assert FakeAgentCoreApp is not None


def test_runtime_namespace_does_not_reexport_provider_api() -> None:
    assert runtime_namespace.__all__ == []
    assert not hasattr(runtime_namespace, "AgentCoreRuntimeHost")
