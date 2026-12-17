"""Detailed AIGP adoption, lazy integrations, and execution composition."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from pydantic import ValidationError

from agentic_harness import (
    CORE_PROFILE,
    AdoptionStage,
    CapabilityAdoption,
    HarnessApplication,
    HarnessComposition,
    IdentityObservabilityBridge,
    IntegrationDefinition,
    current_execution_context,
)


def _application() -> HarnessApplication:
    return HarnessApplication(application="composition-test", profile=CORE_PROFILE)


def test_v1_manifest_remains_byte_shape_compatible():
    application = _application()

    assert application.manifest() == {
        "application": "composition-test",
        "profile": "core",
        "capabilities": [
            "contracts",
            "config",
            "identity",
            "observability",
            "context",
            "prompts",
        ],
    }


def test_adoption_stages_are_cumulative():
    adoption = CapabilityAdoption.through("identity", AdoptionStage.TESTED)

    assert adoption.stage is AdoptionStage.TESTED
    assert adoption.installed is True
    assert adoption.configured is True
    assert adoption.wired is True
    assert adoption.tested is True
    assert adoption.live_certified is False
    assert adoption.at_least(AdoptionStage.WIRED)
    assert not adoption.at_least(AdoptionStage.LIVE_CERTIFIED)


def test_adoption_rejects_skipped_stages():
    with pytest.raises(ValidationError, match="must be cumulative"):
        CapabilityAdoption(
            capability="identity",
            installed=True,
            configured=False,
            wired=True,
        )


def test_v2_manifest_reports_each_stage_and_keeps_v1_separate():
    composition = HarnessComposition(_application())
    for capability in CORE_PROFILE.capability_names:
        composition.advance(capability, AdoptionStage.WIRED)

    manifest = composition.manifest_v2()

    assert manifest["contract"] == "agentic.harness.adoption@v2"
    assert manifest["application"] == "composition-test"
    assert manifest["profile"] == "core"
    assert [item["name"] for item in manifest["capabilities"]] == list(
        CORE_PROFILE.capability_names
    )
    assert manifest["summary"]["stage_counts"] == {
        "installed": 6,
        "configured": 6,
        "wired": 6,
        "tested": 0,
        "live_certified": 0,
    }
    assert manifest["summary"]["ready"] is True
    assert manifest["summary"]["live_certified"] is False


def test_required_integration_fails_closed_until_registered():
    composition = HarnessComposition(_application())
    composition.integrations.declare(
        "identity-observability",
        consumer="observability",
        provider="identity",
    )

    with pytest.raises(RuntimeError, match="missing integrations"):
        composition.integrations.require_valid()

    adapter = object()
    composition.integrations.register(
        "identity-observability",
        consumer="observability",
        provider="identity",
        adapter=adapter,
    )

    composition.integrations.require_valid()
    assert (
        composition.integrations.resolve(
            "identity-observability",
            consumer="observability",
            provider="identity",
        )
        is adapter
    )


def test_typed_integration_definition_is_declared_by_composition():
    composition = HarnessComposition(_application())
    composition.declare_integration(
        IntegrationDefinition(
            name="identity-observability",
            consumer="observability",
            provider="identity",
        )
    )

    with pytest.raises(RuntimeError, match="identity-observability"):
        composition.integrations.require_valid()


def test_integration_factory_is_lazy_and_singleton():
    composition = HarnessComposition(_application())
    created: list[object] = []

    def factory() -> object:
        adapter = object()
        created.append(adapter)
        return adapter

    composition.integrations.register(
        "lazy-adapter",
        consumer="observability",
        provider="identity",
        factory=factory,
    )

    assert created == []
    composition.manifest_v2()
    assert created == []

    first = composition.integrations.resolve(
        "lazy-adapter",
        consumer="observability",
        provider="identity",
    )
    second = composition.integrations.resolve(
        "lazy-adapter",
        consumer="observability",
        provider="identity",
    )
    assert first is second
    assert created == [first]


def test_integration_cannot_couple_an_unselected_capability():
    composition = HarnessComposition(_application())

    with pytest.raises(ValueError, match="unselected capabilities: routing"):
        composition.integrations.register(
            "routing-observability",
            consumer="observability",
            provider="routing",
            adapter=object(),
        )


def test_identity_observability_execution_scope_binds_and_restores_context():
    active_evidence: list[object | None] = []
    identity = {"principal_ref": "principal:opaque"}
    evidence = {"agentic.identity.principal.ref": "principal:opaque"}

    @contextmanager
    def evidence_scope(value: object | None):
        active_evidence.append(value)
        try:
            yield
        finally:
            active_evidence.append(None)

    bridge = IdentityObservabilityBridge(
        identity_provider=lambda: identity,
        evidence_projector=lambda value: evidence if value is identity else None,
        evidence_scope=evidence_scope,
    )
    composition = HarnessComposition(_application())
    composition.register_identity_observability_bridge(bridge=bridge)
    scope = composition.execution_scope()

    assert current_execution_context() is None
    with scope.activate(
        "journey-123",
        authority={"authority_ref": "authority:opaque"},
        attributes={"phase": "ingress"},
    ) as execution:
        assert current_execution_context() is execution
        assert execution.identity is identity
        assert execution.identity_evidence is evidence
        assert execution.attributes == {"phase": "ingress"}
        assert active_evidence == [evidence]

    assert current_execution_context() is None
    assert active_evidence == [evidence, None]


def test_composition_validation_requires_requested_adoption_stage():
    composition = HarnessComposition(_application())
    for capability in CORE_PROFILE.capability_names:
        composition.advance(capability, AdoptionStage.CONFIGURED)

    with pytest.raises(RuntimeError, match="have not reached wired"):
        composition.require_adoption()

    for capability in CORE_PROFILE.capability_names:
        composition.advance(capability, AdoptionStage.WIRED)
    composition.require_adoption()
