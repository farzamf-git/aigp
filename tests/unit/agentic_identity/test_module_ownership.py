"""Identity ownership paths, configuration, and compatibility contracts."""

import ast
import importlib
import sys
from pathlib import Path

import pytest

import agentic_harness.shared.identity
from agentic_harness.shared.identity.actors.models import ActorBinding
from agentic_harness.shared.identity.authentication.models import IdentityProviderKind
from agentic_harness.shared.identity.config import (
    BaseAuthConfig,
    BaseOidcAuthConfig,
    BaseWorkloadAuthConfig,
)

IDENTITY_SOURCE = (
    Path(__file__).resolve().parents[3]
    / "blueprints"
    / "shared"
    / "identity"
    / "src"
    / "agentic_harness.shared.identity"
)
PROVIDER_NEUTRAL_DOMAINS = (
    "authentication",
    "actors",
    "delegation",
    "authorization",
    "credentials",
    "audit",
)


def test_owner_local_auth_configuration_is_exported_from_identity() -> None:
    assert agentic_harness.shared.identity.BaseAuthConfig is BaseAuthConfig
    assert agentic_harness.shared.identity.BaseOidcAuthConfig is BaseOidcAuthConfig
    assert agentic_harness.shared.identity.BaseWorkloadAuthConfig is BaseWorkloadAuthConfig


def test_owner_local_auth_configuration_preserves_provider_defaults() -> None:
    entra = BaseOidcAuthConfig(provider="entra_id")
    cognito = BaseOidcAuthConfig(provider="cognito")

    assert entra.subject_claim == "oid"
    assert entra.client_claim == "azp"
    assert entra.provider_tenant_claim == "tid"
    assert entra.roles_claim == "roles"
    assert cognito.subject_claim == "sub"
    assert cognito.client_claim == "client_id"
    assert cognito.provider_tenant_claim == "tenant_id"
    assert cognito.roles_claim == "cognito:groups"


def test_owner_local_auth_configuration_preserves_fail_closed_profiles() -> None:
    with pytest.raises(ValueError, match="auth.jwt.enabled"):
        BaseAuthConfig(enabled=True, mode="oidc", jwt={"enabled": False})
    with pytest.raises(ValueError, match="allowed_workload_ids"):
        BaseAuthConfig(
            enabled=True,
            mode="workload",
            workload={"enabled": True, "security_domain_id": "internal"},
        )


def test_historical_model_paths_reexport_canonical_classes() -> None:
    legacy_models = importlib.import_module("agentic_harness.shared.identity.models")

    assert legacy_models.ActorBinding is ActorBinding
    assert legacy_models.IdentityProviderKind is IdentityProviderKind


def test_historical_lambda_module_alias_preserves_monkeypatch_seam() -> None:
    legacy = importlib.import_module("agentic_harness.shared.identity.integrations.lambda_function")
    canonical = importlib.import_module(
        "agentic_harness.shared.identity.integrations.gateway.lambda_function"
    )

    assert legacy is canonical


def test_provider_neutral_model_import_does_not_eagerly_load_boto3() -> None:
    previous = sys.modules.pop("boto3", None)
    try:
        importlib.reload(
            importlib.import_module("agentic_harness.shared.identity.authentication.models")
        )
        assert "boto3" not in sys.modules
    finally:
        if previous is not None:
            sys.modules["boto3"] = previous


def test_provider_neutral_domains_do_not_import_provider_integrations() -> None:
    violations: list[str] = []
    for domain in PROVIDER_NEUTRAL_DOMAINS:
        for source in (IDENTITY_SOURCE / domain).rglob("*.py"):
            tree = ast.parse(source.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                    "agentic_harness.shared.identity.integrations"
                ):
                    violations.append(f"{source.relative_to(IDENTITY_SOURCE)}:{node.lineno}")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("agentic_harness.shared.identity.integrations"):
                            violations.append(
                                f"{source.relative_to(IDENTITY_SOURCE)}:{node.lineno}"
                            )

    assert violations == []
