from __future__ import annotations

import hashlib
import json

import pytest

from agentic_harness_testing import (
    AdoptionPlanFragment,
    ApplicationAdapterBinding,
    ApplicationAdoptionManifest,
    ApplicationAssertion,
    ProviderLiveBinding,
    validate_application_adoption,
)
from agentic_harness_testing.catalog import CatalogValidationError
from agentic_harness_testing.contracts import (
    CapabilityCatalog,
    CapabilityManifest,
    ProbeDefinition,
    ProviderLiveRequirement,
    RunnerKind,
)


def _catalog() -> CapabilityCatalog:
    return CapabilityCatalog(
        manifests=(
            CapabilityManifest(
                capability="contracts",
                owner="agentic-contracts",
                catalog_ref="contracts",
                fingerprint_paths=("blueprints/shared/contracts/**",),
                probes=(),
                provider_live_requirements=(
                    ProviderLiveRequirement(
                        requirement_id="provider-live.contracts",
                        evidence_contract="agentic.testing.provider-live-evidence@v1",
                        description="Prove the selected provider contract.",
                    ),
                ),
            ),
        )
    )


def _manifest() -> ApplicationAdoptionManifest:
    capabilities = ("contracts",)
    adapters = (
        ApplicationAdapterBinding(
            capability="contracts",
            module="agentic_harness_testing.adoption.validation",
            role="validate public interfaces",
            entrypoint="validate_application_adoption",
            conformance_probe_id="reference.adapter.contracts",
        ),
    )
    return ApplicationAdoptionManifest(
        application_id="reference-app",
        profile="full",
        capabilities=capabilities,
        capability_digest=hashlib.sha256(
            json.dumps(capabilities, separators=(",", ":")).encode()
        ).hexdigest(),
        adapters=adapters,
        binding_digest=hashlib.sha256(
            json.dumps(
                [adapter.model_dump(mode="json") for adapter in adapters],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        provider_live_bindings=(
            ProviderLiveBinding(
                requirement_id="provider-live.contracts",
                probe_ids=("reference.interfaces.live",),
            ),
        ),
        assertions=(
            ApplicationAssertion(
                assertion_id="reference.business.outcome",
                kind="business-journey",
                input_ref="assets/reference-input.json",
                expected_outcome="ACCEPTED",
            ),
        ),
        fragment=AdoptionPlanFragment(
            application_id="reference-app",
            profile="full",
            fingerprint_paths=("reference_app/**",),
            probes=(
                ProbeDefinition(
                    probe_id="reference.adapter.contracts",
                    title="contracts adapter",
                    owner="reference-app",
                    phase="local",
                    runner_kind=RunnerKind.ADAPTER,
                    runner_ref="reference:contracts",
                ),
            ),
        ),
        source_fingerprint="c" * 64,
    )


def test_application_adoption_covers_selected_live_requirements() -> None:
    manifest = _manifest()

    assert (
        validate_application_adoption(
            manifest,
            _catalog(),
            expected_capabilities=("contracts",),
        )
        is manifest
    )


def test_application_adoption_rejects_unmapped_live_requirement() -> None:
    incomplete = _manifest().model_copy(update={"provider_live_bindings": ()})

    with pytest.raises(CatalogValidationError, match="missing=.*provider-live.contracts"):
        validate_application_adoption(incomplete, _catalog())


def test_application_adoption_keeps_business_assertions_opaque() -> None:
    manifest = _manifest()

    assertion = manifest.assertions[0]
    assert assertion.kind == "business-journey"
    assert assertion.expected_outcome == "ACCEPTED"


def test_application_adapter_conformance_is_bound_to_a_declared_probe() -> None:
    manifest = _manifest()
    adapter = manifest.adapters[0].model_copy(
        update={"conformance_probe_id": "reference.adapter.missing"}
    )
    encoded = json.dumps(
        [adapter.model_dump(mode="json")],
        sort_keys=True,
        separators=(",", ":"),
    ).encode()

    payload = manifest.model_dump(mode="json")
    payload["adapters"] = [adapter.model_dump(mode="json")]
    payload["binding_digest"] = hashlib.sha256(encoded).hexdigest()

    with pytest.raises(ValueError, match="conformance probes are not declared"):
        ApplicationAdoptionManifest.model_validate(payload)


def test_application_adoption_rejects_unresolvable_adapter_callable() -> None:
    manifest = _manifest()

    with pytest.raises(CatalogValidationError, match="non-callable"):
        validate_application_adoption(
            manifest,
            _catalog(),
            entrypoint_resolver=lambda _module, _entrypoint: None,
        )


def test_application_adoption_rejects_stale_capability_digest() -> None:
    payload = _manifest().model_dump(mode="json")
    payload["capability_digest"] = "0" * 64

    with pytest.raises(ValueError, match="capability digest"):
        ApplicationAdoptionManifest.model_validate(payload)


def test_application_adoption_rejects_stale_adapter_digest() -> None:
    payload = _manifest().model_dump(mode="json")
    payload["binding_digest"] = "0" * 64

    with pytest.raises(ValueError, match="adapter-binding digest"):
        ApplicationAdoptionManifest.model_validate(payload)
