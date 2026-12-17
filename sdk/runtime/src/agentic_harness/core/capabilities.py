"""Canonical AIGP capability vocabulary and ordered catalog."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class HarnessDomain(StrEnum):
    """Stable repository and adoption domains exposed to consumers."""

    SHARED = "shared"
    GOVERNANCE = "governance"
    EXECUTION = "execution"
    CONTROL_PLANE = "control_plane"
    DELIVERY = "delivery"


class HarnessCapability(ImmutableSchema):
    """One independently installable AIGP capability."""

    name: str = Field(min_length=1)
    distribution: str = Field(min_length=1)
    import_name: str = Field(min_length=1)
    folder: str = Field(min_length=1)
    domain: HarnessDomain
    package_requires: tuple[str, ...] = ()
    profile_requires: tuple[str, ...] = ()
    integrates_with: tuple[str, ...] = ()
    required: bool = False

    @property
    def dependencies(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.package_requires, *self.profile_requires)))

    @property
    def plane(self) -> HarnessDomain:
        return self.domain


def _capability(
    name: str,
    folder: str,
    domain: HarnessDomain,
    *,
    package_requires: tuple[str, ...] = (),
    profile_requires: tuple[str, ...] = (),
    integrates_with: tuple[str, ...] = (),
    required: bool = False,
    distribution: str | None = None,
    import_name: str | None = None,
) -> HarnessCapability:
    if domain is HarnessDomain.DELIVERY:
        default_distribution = "aigp-agentic-harness-delivery"
        default_import_name = f"agentic_harness_delivery.{name}"
    else:
        default_distribution = "aigp-agentic-harness"
        domain_package = {
            HarnessDomain.SHARED: "shared",
            HarnessDomain.GOVERNANCE: "governance",
            HarnessDomain.EXECUTION: "execution",
            HarnessDomain.CONTROL_PLANE: "control_plane",
        }[domain]
        default_import_name = f"agentic_harness.{domain_package}.{name}"
    return HarnessCapability(
        name=name,
        distribution=distribution or default_distribution,
        import_name=import_name or default_import_name,
        folder=folder,
        domain=domain,
        package_requires=package_requires,
        profile_requires=profile_requires,
        integrates_with=integrates_with,
        required=required,
    )


CAPABILITIES: tuple[HarnessCapability, ...] = (
    _capability("contracts", "shared/contracts", HarnessDomain.SHARED, required=True),
    _capability(
        "config",
        "shared/config",
        HarnessDomain.SHARED,
        package_requires=("contracts",),
        required=True,
    ),
    _capability(
        "aws",
        "shared/aws",
        HarnessDomain.SHARED,
        package_requires=("config",),
    ),
    _capability(
        "identity",
        "shared/identity",
        HarnessDomain.SHARED,
        package_requires=("contracts", "config"),
        profile_requires=("config",),
        integrates_with=("policies", "gateway", "hitl"),
        required=True,
    ),
    _capability(
        "observability",
        "shared/observability",
        HarnessDomain.SHARED,
        package_requires=("contracts", "config"),
        required=True,
    ),
    _capability(
        "context",
        "shared/context",
        HarnessDomain.SHARED,
        package_requires=("contracts", "config", "identity", "observability"),
        integrates_with=(
            "cache",
            "durable",
            "evaluation",
            "hitl",
            "inference",
            "memory",
            "orchestration",
            "prompts",
            "rag",
            "registry",
        ),
        required=True,
    ),
    _capability(
        "prompts",
        "shared/prompts",
        HarnessDomain.SHARED,
        package_requires=("contracts", "config", "context"),
        integrates_with=("evaluation", "inference", "rag", "registry"),
        required=True,
    ),
    _capability(
        "policies",
        "governance/policies",
        HarnessDomain.GOVERNANCE,
        package_requires=("contracts",),
        profile_requires=("identity",),
        integrates_with=("gateway", "rag", "routing"),
    ),
    _capability(
        "guardrails",
        "governance/guardrails",
        HarnessDomain.GOVERNANCE,
        package_requires=("contracts", "config"),
        profile_requires=("observability",),
        integrates_with=("inference", "rag", "routing", "deployment"),
    ),
    _capability(
        "hitl",
        "governance/hitl",
        HarnessDomain.GOVERNANCE,
        package_requires=("config", "context"),
        profile_requires=("identity", "observability", "policies"),
        integrates_with=("durable",),
    ),
    _capability(
        "evaluation",
        "governance/evaluation",
        HarnessDomain.GOVERNANCE,
        package_requires=("contracts", "config"),
        profile_requires=("observability", "prompts"),
        integrates_with=("ci", "cd", "rag", "routing"),
    ),
    _capability(
        "health",
        "governance/health",
        HarnessDomain.GOVERNANCE,
        package_requires=("contracts", "config", "observability"),
        profile_requires=("config", "identity", "registry"),
        integrates_with=("agentcore_runtime", "rag", "routing", "cd"),
    ),
    _capability(
        "finops",
        "governance/finops",
        HarnessDomain.GOVERNANCE,
        package_requires=("config",),
        profile_requires=("contracts", "identity", "observability"),
        integrates_with=(
            "cache",
            "deployment",
            "evaluation",
            "inference",
            "rag",
            "routing",
        ),
    ),
    _capability(
        "agentcore_runtime",
        "execution/agentcore_runtime",
        HarnessDomain.EXECUTION,
        package_requires=("contracts", "config", "observability"),
        profile_requires=("health", "identity", "memory", "observability", "orchestration"),
        integrates_with=("gateway", "durable"),
        distribution="aigp-agentic-harness",
        import_name="agentic_harness.execution.runtime.agentcore",
    ),
    _capability(
        "inference",
        "execution/inference",
        HarnessDomain.EXECUTION,
        package_requires=("aws", "config", "contracts", "guardrails", "observability"),
        profile_requires=("gateway", "routing"),
        integrates_with=("cache", "finops", "identity", "prompts", "rag"),
    ),
    _capability(
        "orchestration",
        "execution/orchestration",
        HarnessDomain.EXECUTION,
        package_requires=("contracts", "config"),
        profile_requires=("observability",),
        integrates_with=("durable", "hitl", "evaluation", "rag"),
    ),
    _capability(
        "durable",
        "execution/durable",
        HarnessDomain.EXECUTION,
        package_requires=("config", "context", "observability"),
        profile_requires=("identity", "orchestration"),
        integrates_with=(
            "agentcore_runtime",
            "aws",
            "cache",
            "evaluation",
            "finops",
            "guardrails",
            "health",
            "hitl",
            "memory",
            "policies",
            "prompts",
            "rag",
            "registry",
            "routing",
        ),
    ),
    _capability(
        "memory",
        "execution/memory",
        HarnessDomain.EXECUTION,
        package_requires=("aws", "contracts", "config", "context"),
        profile_requires=("identity", "observability"),
        integrates_with=("cache", "rag"),
    ),
    _capability(
        "cache",
        "execution/cache",
        HarnessDomain.EXECUTION,
        package_requires=("config",),
        profile_requires=(
            "contracts",
            "config",
            "identity",
            "observability",
            "policies",
            "prompts",
        ),
        integrates_with=(
            "durable",
            "evaluation",
            "finops",
            "gateway",
            "guardrails",
            "health",
            "inference",
            "memory",
            "rag",
            "routing",
        ),
    ),
    _capability(
        "rag",
        "execution/rag",
        HarnessDomain.EXECUTION,
        package_requires=("config", "context", "contracts"),
        profile_requires=(
            "guardrails",
            "identity",
            "observability",
            "policies",
        ),
        integrates_with=(
            "cache",
            "durable",
            "evaluation",
            "finops",
            "gateway",
            "health",
            "hitl",
            "inference",
            "memory",
            "orchestration",
            "prompts",
            "registry",
            "routing",
        ),
    ),
    _capability(
        "gateway",
        "control_plane/gateway",
        HarnessDomain.CONTROL_PLANE,
        package_requires=("config", "contracts", "identity", "observability", "policies"),
        profile_requires=("registry",),
        integrates_with=("routing", "cache", "inference", "rag"),
    ),
    _capability(
        "registry",
        "control_plane/registry",
        HarnessDomain.CONTROL_PLANE,
        package_requires=("config", "context", "contracts", "identity", "prompts"),
        profile_requires=("observability",),
        integrates_with=("gateway", "routing", "health", "evaluation", "policies", "rag"),
    ),
    _capability(
        "routing",
        "control_plane/routing",
        HarnessDomain.CONTROL_PLANE,
        package_requires=(
            "config",
            "contracts",
            "observability",
        ),
        profile_requires=(
            "gateway",
            "registry",
            "policies",
            "health",
            "cache",
            "finops",
            "guardrails",
            "identity",
        ),
        integrates_with=("inference", "prompts", "evaluation", "rag"),
    ),
    _capability(
        "deployment",
        "delivery/deployment",
        HarnessDomain.DELIVERY,
        package_requires=("config",),
        profile_requires=("observability",),
        integrates_with=("rag",),
    ),
    _capability(
        "iam",
        "delivery/iam",
        HarnessDomain.DELIVERY,
        package_requires=("aws", "deployment"),
        profile_requires=("config", "identity", "observability", "policies"),
        integrates_with=("cd", "ci", "gateway", "agentcore_runtime", "rag"),
    ),
    _capability(
        "ci",
        "delivery/ci",
        HarnessDomain.DELIVERY,
        package_requires=("config", "contracts", "evaluation"),
        profile_requires=("observability",),
        integrates_with=("rag",),
    ),
    _capability(
        "cd",
        "delivery/cd",
        HarnessDomain.DELIVERY,
        package_requires=("config", "contracts"),
        profile_requires=(
            "ci",
            "deployment",
            "evaluation",
            "health",
            "identity",
            "observability",
            "policies",
        ),
        integrates_with=(
            "agentcore_runtime",
            "cache",
            "durable",
            "finops",
            "gateway",
            "guardrails",
            "iam",
            "inference",
            "memory",
            "orchestration",
            "prompts",
            "rag",
            "registry",
            "routing",
        ),
    ),
)

CAPABILITY_BY_NAME = {capability.name: capability for capability in CAPABILITIES}


def capabilities_for(names: Iterable[str]) -> tuple[HarnessCapability, ...]:
    """Resolve catalog entries in canonical order."""

    requested = set(names)
    unknown = requested - CAPABILITY_BY_NAME.keys()
    if unknown:
        raise ValueError(f"Unknown AIGP capabilities: {', '.join(sorted(unknown))}")
    return tuple(capability for capability in CAPABILITIES if capability.name in requested)


HarnessPlane = HarnessDomain
