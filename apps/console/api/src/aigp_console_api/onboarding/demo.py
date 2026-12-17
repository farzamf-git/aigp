"""Demo-mode onboarding wiring: a shared-key source verifier instead of a KMS/SLSA trust chain.

Enable only when the hardening mode is demo (production/hardening.toml or
AIGP_HARDENING_MODE)::

    AIGP_CONSOLE_ONBOARDING_FACTORY=aigp_console_api.onboarding.demo:install
    AIGP_CONSOLE_DEMO_SIGNING_KEY=<random secret shared with the demo CI>

The demo CI signs the DSSE pre-authentication bytes with HMAC-SHA256 and that
key. Builder, build type, parameters and repository are taken from the signed
statement rather than a pinned platform policy, so anyone holding the key is a
trusted builder. Every other check in ``verified_application_manifest`` still
runs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from aigp_console_api.demo_mode import require_demo
from aigp_console_api.onboarding.adopter_manifest import ApplicationSchemaManifest
from aigp_console_api.onboarding.attestations import (
    EnvelopeSignature,
    SourceModelEnvelope,
    SourceModelExpectations,
    _decode_base64,
)
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.contract_config_routes import ContractConfigurationService

DEMO_SIGNER = "signer:demo"
ARTIFACT_NAME = "schema-manifest.json"


def demo_signature(key: bytes, authenticated_bytes: bytes) -> str:
    """Signature the demo CI attaches to a DSSE envelope."""
    return base64.urlsafe_b64encode(hmac.new(key, authenticated_bytes, hashlib.sha256).digest()).decode()


class DemoSignatureVerifier:
    def __init__(self, key: bytes):
        self._key = key

    def verify(self, *, authenticated_bytes: bytes, signatures: tuple[EnvelopeSignature, ...]) -> frozenset[str]:
        expected = demo_signature(self._key, authenticated_bytes)
        if any(hmac.compare_digest(signature.sig, expected) for signature in signatures):
            return frozenset({DEMO_SIGNER})
        return frozenset()


def _demo_resolver(repository, verifier: DemoSignatureVerifier):
    def resolve(binding, payload, principal):
        # The statement is read here only to shape expectations; the verifier
        # still authenticates these exact bytes before anything is trusted.
        envelope = SourceModelEnvelope.model_validate(parse_finite_json(
            repository.get_artifact(binding.scope_ref, payload.source_model_attestation),
            maximum_bytes=3 * 1024 * 1024))
        statement = parse_finite_json(_decode_base64(envelope.payload), maximum_bytes=1024 * 1024)
        manifest = ApplicationSchemaManifest.model_validate(parse_finite_json(
            repository.get_artifact(binding.scope_ref, payload.schema_manifest), maximum_bytes=1024 * 1024))
        definition = statement["predicate"]["buildDefinition"]
        dependency = definition["resolvedDependencies"][0]
        expectations = SourceModelExpectations(
            artifact_name=ARTIFACT_NAME,
            signer_builder_pairs=frozenset({(DEMO_SIGNER, statement["predicate"]["runDetails"]["builder"]["id"])}),
            build_type=definition["buildType"],
            external_parameters=definition["externalParameters"],
            source_repository_uri=dependency["uri"],
            source_repository_ref=manifest.source_binding.repository_ref,
            source_policy_ref=binding.source_policy_ref,
            source_revision=dependency["digest"]["gitCommit"],
            application_ref=binding.application_ref,
            environment=binding.environment,
            scope_ref=binding.scope_ref,
            sdk_release_ref=manifest.sdk_release_ref,
        )
        return expectations, verifier
    return resolve


def install(service) -> None:
    """``AIGP_CONSOLE_ONBOARDING_FACTORY`` hook; refuses to run unless the hardening mode is demo."""
    require_demo("Demo onboarding wiring")
    key = os.getenv("AIGP_CONSOLE_DEMO_SIGNING_KEY", "")
    if len(key) < 32:
        raise RuntimeError("AIGP_CONSOLE_DEMO_SIGNING_KEY must hold at least 32 characters")
    service.contract_configuration_service = ContractConfigurationService(
        service, source_verification_resolver=_demo_resolver(service.repository, DemoSignatureVerifier(key.encode())))
