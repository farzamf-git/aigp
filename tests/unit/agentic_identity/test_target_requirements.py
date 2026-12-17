"""Canonical target identity requirement tests."""

import pytest

from agentic_harness.control_plane.registry import RegistryIdentityRequirements
from agentic_harness.shared.identity import TargetIdentityRequirements


def test_registry_uses_identity_owned_target_requirements():
    assert RegistryIdentityRequirements is TargetIdentityRequirements


def test_delegated_target_requires_principal_and_delegation_evidence():
    with pytest.raises(ValueError, match="principal and delegation"):
        TargetIdentityRequirements(
            target_id="tool",
            authentication="delegated",
        )


def test_target_compatibility_is_not_an_authorization_decision():
    requirements = TargetIdentityRequirements(
        target_id="tool",
        audience="api://tool",
        allowed_workload_refs=("workload-a",),
        actor_binding_refs=("actor-a",),
    )
    assert requirements.compatible(
        workload_ref="workload-a",
        actor_binding_ref="actor-a",
        audience="api://tool",
    )
    assert not requirements.compatible(
        workload_ref=None,
        actor_binding_ref="actor-a",
        audience="api://tool",
    )
