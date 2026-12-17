"""Compile a ``ControlBundle`` into a signed compiled bundle, and read it back.

Producer and reader share these constants so the two can never drift. The
reader is :func:`load_signed_compiled_configuration` (no new reader); the
expectation comes from the authoritative head (DynamoDB, or its AppConfig
pointer cache), never from the downloaded objects.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from agentic_harness.core.control_bundle import ControlBundle
from agentic_harness.core.control_catalog import ControlCatalog
from agentic_harness.core.gateway_policies import GatewayPolicySet
from agentic_harness.shared.config.canonical import (
    CANONICALIZATION_VERSION,
    canonical_bytes,
    parse_finite_json,
)
from agentic_harness.shared.config.compiled import (
    MAX_ARTIFACT_BYTES,
    CompiledBindingSubject,
    CompiledBundleExpectation,
)
from agentic_harness.shared.config.signed import (
    SignatureVerifier,
    load_signed_compiled_configuration,
)

CONTROL_BUNDLE_PAYLOAD_TYPE = "application/vnd.aigp.control-bundle+json"
CONTROL_BUNDLE_APPLICATION_REF = "application:aigp-control"
CONFIGURATION_FILENAME = "effective-configuration.json"
CATALOG_FILENAME = "control-catalog.json"
POLICIES_FILENAME = "gateway-policies.json"
_GENERATOR = "aigp-control-bundle-publisher-v1"
_TEMPLATE = "control-bundle-head"


def _sha(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def compile_control_bundle(
    bundle: ControlBundle, *, environment: str, source_ref: str, catalog: ControlCatalog | None = None,
    policies: GatewayPolicySet | None = None,
) -> tuple[bytes, dict[str, bytes], CompiledBundleExpectation]:
    """Return ``(manifest, files, expectation)``; the signed manifest pins every file.

    A ``ControlCatalog`` (CTL-3) and a ``GatewayPolicySet`` (CTL-5) are published
    with their bundle under the same manifest, so one head commits all or none.
    """
    if catalog is not None:
        _check_pair(bundle, catalog)
    if policies is not None:
        _check_policies(bundle, policies)
    subject = CompiledBindingSubject(
        application_ref=CONTROL_BUNDLE_APPLICATION_REF, environment=environment,
        scope_ref=bundle.scope_ref, target_binding_ref=_TEMPLATE, source_subject_ref=source_ref,
        sdk_release_ref=bundle.schema_version, adopter_ref="aigp", compiler_revision=_GENERATOR,
        compilation_ref=bundle.ref,
    )
    files = {CONFIGURATION_FILENAME: canonical_bytes({
        "schema_version": "aigp.compiled-configuration.v1", **subject.model_dump(),
        "settings": bundle, "runtime_binding_plan": {}, "secret_policies": [],
    })}
    if catalog is not None:
        files[CATALOG_FILENAME] = canonical_bytes(catalog)
    if policies is not None:
        files[POLICIES_FILENAME] = canonical_bytes(policies)
    manifest = canonical_bytes({
        "schema_version": "aigp.generated-bundle.v1", "canonicalization_revision": CANONICALIZATION_VERSION,
        "generator_version": _GENERATOR, "subject": subject, "wiring_template_ref": _TEMPLATE,
        "files": [{"filename": name, "size_bytes": len(data), "digest": _sha(data)} for name, data in files.items()],
    })
    expectation = CompiledBundleExpectation(
        bundle_digest=_sha(manifest), subject=subject,
        generator_version=_GENERATOR, wiring_template_ref=_TEMPLATE,
    )
    return manifest, files, expectation


def _check_pair(bundle: ControlBundle, catalog: ControlCatalog) -> None:
    if catalog.bundle_ref != bundle.ref or catalog.bundle_digest != bundle.digest:
        raise ValueError("Control catalog is bound to another bundle")
    if not set(catalog.named_arns()) <= set(bundle.catalog_arns):
        raise ValueError("Control catalog names an ARN outside its bundle catalog_arns")


def _check_policies(bundle: ControlBundle, policies: GatewayPolicySet) -> None:
    if policies.bundle_ref != bundle.ref or policies.bundle_digest != bundle.digest:
        raise ValueError("Gateway policy set is bound to another bundle")


def _no_runtime_bindings(_subject, plan, policies) -> None:
    if plan or policies:
        raise ValueError("A control bundle carries no runtime bindings or secret policies")


def read_control_bundle(
    envelope: bytes,
    files: Mapping[str, bytes],
    *,
    expected: CompiledBundleExpectation,
    verifiers: Mapping[str, SignatureVerifier],
) -> tuple[ControlBundle, ControlCatalog | None]:
    """Verify signer, payload type, digests and subject; return the bundle and its paired catalog."""
    loaded = load_signed_compiled_configuration(
        envelope, files,
        payload_type=CONTROL_BUNDLE_PAYLOAD_TYPE, verifiers=verifiers, expected=expected,
        settings_validator=ControlBundle.model_validate, binding_validator=_no_runtime_bindings,
    )
    bundle = loaded.settings
    if bundle.scope_ref != expected.subject.scope_ref or bundle.ref != expected.subject.compilation_ref:
        raise ValueError("Control bundle belongs to another scope or version")
    catalog = None
    if CATALOG_FILENAME in files:  # already digest-verified against the signed manifest
        catalog = ControlCatalog.model_validate(parse_finite_json(files[CATALOG_FILENAME],
                                                                  maximum_bytes=MAX_ARTIFACT_BYTES))
        _check_pair(bundle, catalog)
    if POLICIES_FILENAME in files:
        _paired_policies(bundle, files)
    return bundle, catalog


def _paired_policies(bundle: ControlBundle, files: Mapping[str, bytes]) -> GatewayPolicySet:
    policies = GatewayPolicySet.model_validate(parse_finite_json(files[POLICIES_FILENAME],
                                                                 maximum_bytes=MAX_ARTIFACT_BYTES))
    _check_policies(bundle, policies)
    return policies


def read_gateway_policies(
    envelope: bytes,
    files: Mapping[str, bytes],
    *,
    expected: CompiledBundleExpectation,
    verifiers: Mapping[str, SignatureVerifier],
) -> GatewayPolicySet | None:
    """Verify the bundle as :func:`read_control_bundle` does; return its paired Gateway policy set."""
    bundle, _catalog = read_control_bundle(envelope, files, expected=expected, verifiers=verifiers)
    return _paired_policies(bundle, files) if POLICIES_FILENAME in files else None


__all__ = [
    "CATALOG_FILENAME",
    "CONFIGURATION_FILENAME",
    "CONTROL_BUNDLE_APPLICATION_REF",
    "CONTROL_BUNDLE_PAYLOAD_TYPE",
    "POLICIES_FILENAME",
    "compile_control_bundle",
    "read_control_bundle",
    "read_gateway_policies",
]
