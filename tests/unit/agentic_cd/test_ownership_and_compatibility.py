"""Ownership layout and compatibility facade checks."""

from __future__ import annotations

import ast
from pathlib import Path

from agentic_harness_delivery.cd import (
    ArtifactBindingMode,
    CertificationSuiteBinding,
    DeployableArtifact,
    PromotionCoordinator,
    require_release_certification_binding,
)
from agentic_harness_delivery.cd.contracts import ArtifactBindingMode as OwnedArtifactBindingMode
from agentic_harness_delivery.cd.coordinator import (
    PromotionCoordinator as LegacyPromotionCoordinator,
)
from agentic_harness_delivery.cd.evidence import EnvelopePromotionRecorder
from agentic_harness_delivery.cd.models import DeployableArtifact as LegacyDeployableArtifact
from agentic_harness_delivery.cd.profiles import BaseCdConfig
from agentic_harness_delivery.cd.protocols import PromotionRecorder

ROOT = Path(__file__).parents[3]
CD_SOURCE = ROOT / "sdk" / "delivery" / "src" / "agentic_harness_delivery" / "cd"


def test_public_and_legacy_imports_resolve_to_owned_implementations() -> None:
    assert ArtifactBindingMode is OwnedArtifactBindingMode
    assert DeployableArtifact is LegacyDeployableArtifact
    assert PromotionCoordinator is LegacyPromotionCoordinator
    assert (
        PromotionCoordinator.__module__ == "agentic_harness_delivery.cd.orchestration.coordinator"
    )
    assert DeployableArtifact.__module__ == "agentic_harness_delivery.cd.contracts.models"
    assert EnvelopePromotionRecorder.__module__ == "agentic_harness_delivery.cd.evidence.events"
    assert PromotionRecorder.__module__ == "agentic_harness_delivery.cd.integrations.ports"
    assert CertificationSuiteBinding.__module__ == "agentic_harness_delivery.cd.contracts.models"
    assert (
        require_release_certification_binding.__module__
        == "agentic_harness_delivery.cd.policy.certification_binding"
    )


def test_implementation_lives_under_declared_ownership_folders() -> None:
    expected = {
        "compatibility",
        "contracts",
        "evidence",
        "integrations",
        "orchestration",
        "policy",
        "profiles",
    }
    assert expected.issubset({path.name for path in CD_SOURCE.iterdir() if path.is_dir()})


def test_cd_provider_neutral_implementation_has_no_aws_or_workload_imports() -> None:
    workload_roots = {
        "agentic",
        "agentic_harness_testing",
        "app",
        "configs",
        "deploy",
        "example_application_testing",
    }
    for source in CD_SOURCE.rglob("*.py"):
        imports: set[str] = set()
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        violations = {
            imported
            for imported in imports
            if imported.split(".", 1)[0] in workload_roots
            or imported == "agentic_harness.shared.identity"
            or imported.startswith("agentic_harness.shared.identity.")
            or imported == "agentic_harness.shared.observability"
            or imported.startswith("agentic_harness.shared.observability.")
        }
        assert not violations, f"{source.relative_to(CD_SOURCE)} imports {sorted(violations)}"
        if not source.is_relative_to(CD_SOURCE / "integrations" / "aws"):
            provider_imports = {
                imported
                for imported in imports
                if imported.split(".", 1)[0] in {"boto3", "botocore"}
            }
            assert not provider_imports, (
                f"{source.relative_to(CD_SOURCE)} imports AWS SDK outside integrations/aws"
            )


def test_production_oriented_cd_defaults_require_exact_certification() -> None:
    config = BaseCdConfig()

    assert config.require_signed_release is True
    assert config.require_exact_artifact_binding is True
    assert config.require_certification_suite_binding is True
