"""Ownership and compatibility tests for the Contracts capability layout."""

from __future__ import annotations

import ast
from pathlib import Path

from agentic_harness.shared.contracts import (
    AgentContractCatalog,
    AgentInvocation,
    BoundAgentContract,
    BoundInterfaceContract,
    ComponentContract,
    ContextContract,
    ContextFirewall,
    ContractCatalog,
    ContractEnvelope,
    EvidenceEnvelope,
    Guardrail,
    InterfaceContract,
    SafeReference,
)
from agentic_harness.shared.contracts.agent_contracts import (
    AgentContractCatalog as LegacyAgentContractCatalog,
)
from agentic_harness.shared.contracts.agent_contracts import (
    BoundAgentContract as LegacyBoundAgentContract,
)
from agentic_harness.shared.contracts.agents import AgentInvocation as OwnedAgentInvocation
from agentic_harness.shared.contracts.components import ComponentContract as LegacyComponentContract
from agentic_harness.shared.contracts.components import ContractEnvelope as LegacyContractEnvelope
from agentic_harness.shared.contracts.context import ContextContract as OwnedContextContract
from agentic_harness.shared.contracts.evidence import EvidenceEnvelope as LegacyEvidenceEnvelope
from agentic_harness.shared.contracts.evidence import SafeReference as LegacySafeReference
from agentic_harness.shared.contracts.firewall import ContextFirewall as LegacyContextFirewall
from agentic_harness.shared.contracts.guardrails import Guardrail as LegacyGuardrail
from agentic_harness.shared.contracts.handoffs import AgentInvocation as LegacyAgentInvocation
from agentic_harness.shared.contracts.interfaces import InterfaceContract as OwnedInterfaceContract
from agentic_harness.shared.contracts.protocols import (
    BoundInterfaceContract as LegacyBoundInterfaceContract,
)
from agentic_harness.shared.contracts.protocols import ContractCatalog as LegacyContractCatalog
from agentic_harness.shared.contracts.protocols import InterfaceContract as LegacyInterfaceContract

PACKAGE_ROOT = (
    Path(__file__).resolve().parents[3]
    / "sdk"
    / "runtime"
    / "src"
    / "agentic_harness"
    / "shared"
    / "contracts"
)


def test_package_root_and_legacy_facades_export_owned_implementations() -> None:
    assert ComponentContract is LegacyComponentContract
    assert ContractEnvelope is LegacyContractEnvelope
    assert InterfaceContract is OwnedInterfaceContract is LegacyInterfaceContract
    assert BoundInterfaceContract is LegacyBoundInterfaceContract
    assert ContractCatalog is LegacyContractCatalog
    assert AgentInvocation is OwnedAgentInvocation is LegacyAgentInvocation
    assert BoundAgentContract is LegacyBoundAgentContract
    assert AgentContractCatalog is LegacyAgentContractCatalog
    assert ContextContract is OwnedContextContract
    assert ContextFirewall is LegacyContextFirewall
    assert EvidenceEnvelope is LegacyEvidenceEnvelope
    assert SafeReference is LegacySafeReference
    assert Guardrail is LegacyGuardrail


def test_legacy_flat_modules_are_explicit_facades() -> None:
    for relative_path in (
        "protocols.py",
        "handoffs.py",
        "agent_contracts.py",
        "firewall.py",
    ):
        tree = ast.parse((PACKAGE_ROOT / relative_path).read_text(encoding="utf-8"))
        definitions = (
            ast.ClassDef,
            ast.FunctionDef,
            ast.AsyncFunctionDef,
        )
        assert not any(isinstance(node, definitions) for node in tree.body), relative_path


def test_provider_neutral_ownership_modules_have_no_harness_or_app_dependencies() -> None:
    forbidden = {
        "agentic_harness.execution.cache",
        "agentic_harness.control_plane.gateway",
        "agentic_harness.governance.guardrails",
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "agentic_harness.control_plane.registry",
        "app",
        "boto3",
        "botocore",
        "opentelemetry",
    }
    for module in PACKAGE_ROOT.rglob("*.py"):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.partition(".")[0])
        assert not roots.intersection(forbidden), module.relative_to(PACKAGE_ROOT)
