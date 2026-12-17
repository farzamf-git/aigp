"""Verify external source/model manifests without trusting their self-declared signer.

DSSE authentication covers the original serialized statement bytes and its
payload type. Provider cryptography/revocation remains a fixed verifier port.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import Field

from agentic_harness.shared.config.signed import dsse_pae
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.adopter_manifest import ApplicationSchemaManifest
from aigp_console_api.onboarding.canonical import canonical_bytes, parse_finite_json

PAYLOAD_TYPE = "application/vnd.in-toto+json"
STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://slsa.dev/provenance/v1"


class EnvelopeSignature(ImmutableSchema):
    keyid: str | None = Field(default=None, max_length=1024)
    sig: str = Field(min_length=1, max_length=128 * 1024)


class SourceModelEnvelope(ImmutableSchema):
    payloadType: Literal["application/vnd.in-toto+json"]
    payload: str = Field(min_length=1, max_length=2 * 1024 * 1024)
    signatures: tuple[EnvelopeSignature, ...] = Field(min_length=1, max_length=16)


class SourceModelSignatureVerifier(Protocol):
    def verify(self, *, authenticated_bytes: bytes, signatures: tuple[EnvelopeSignature, ...]) -> frozenset[str]:
        """Return current trusted signer identities after real cryptographic verification."""


@dataclass(frozen=True)
class SourceModelExpectations:
    artifact_name: str
    signer_builder_pairs: frozenset[tuple[str, str]]
    build_type: str
    external_parameters: dict
    source_repository_uri: str
    source_repository_ref: str
    source_policy_ref: str
    source_revision: str
    application_ref: str
    environment: str
    scope_ref: str
    sdk_release_ref: str


def _decode_base64(value: str) -> bytes:
    # DSSE permits both standard and URL-safe alphabets.
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (ValueError, TypeError) as error:
        raise ValueError("Source envelope encoding is invalid") from error


def verified_application_manifest(
    manifest_bytes: bytes,
    envelope_bytes: bytes,
    *,
    expectations: SourceModelExpectations,
    verifier: SourceModelSignatureVerifier,
) -> ApplicationSchemaManifest:
    envelope = SourceModelEnvelope.model_validate(
        parse_finite_json(envelope_bytes, maximum_bytes=3 * 1024 * 1024)
    )
    statement_bytes = _decode_base64(envelope.payload)
    if len(statement_bytes) > 1024 * 1024:
        raise ValueError("Source statement exceeds its approved size")
    signer_ids = verifier.verify(
        authenticated_bytes=dsse_pae(envelope.payloadType, statement_bytes),
        signatures=envelope.signatures,
    )
    if not signer_ids:
        raise ValueError("No current trusted signer verified the source statement")
    # Parse only the exact bytes supplied to the verifier. Do not re-read or
    # re-parse an envelope after authentication, or reserialize signed bytes.
    statement = parse_finite_json(statement_bytes, maximum_bytes=1024 * 1024)
    if not isinstance(statement, dict) or statement.get("_type") != STATEMENT_TYPE:
        raise ValueError("Unsupported attestation statement type")
    if statement.get("predicateType") != PREDICATE_TYPE:
        raise ValueError("Unsupported source/model provenance predicate")
    subjects = statement.get("subject")
    if not isinstance(subjects, list) or not 1 <= len(subjects) <= 128:
        raise ValueError("Source statement subjects are invalid")
    names = [subject.get("name") for subject in subjects if isinstance(subject, dict)]
    if (
        len(names) != len(subjects)
        or any(not isinstance(name, str) or not name or len(name) > 1024 for name in names)
        or len(names) != len(set(names))
    ):
        raise ValueError("Source statement subjects contain duplicate or invalid names")
    expected_sha = hashlib.sha256(manifest_bytes).hexdigest()
    matched = [
        subject for subject in subjects
        if subject.get("name") == expectations.artifact_name
        and isinstance(subject.get("digest"), dict)
        and subject["digest"].get("sha256") == expected_sha
    ]
    if len(matched) != 1:
        raise ValueError("Provenance subject does not bind the exact manifest bytes")
    predicate = statement.get("predicate", {})
    if not isinstance(predicate, dict):
        raise ValueError("Source provenance predicate is invalid")
    definition, details = predicate.get("buildDefinition", {}), predicate.get("runDetails", {})
    if not isinstance(definition, dict) or not isinstance(details, dict):
        raise ValueError("Source provenance build/run fields are invalid")
    builder = details.get("builder", {})
    if not isinstance(builder, dict) or not any(
        (signer, builder.get("id")) in expectations.signer_builder_pairs for signer in signer_ids
    ):
        raise ValueError("Signer is not trusted for this builder identity")
    if definition.get("buildType") != expectations.build_type:
        raise ValueError("Source/model build type differs from approved policy")
    parameters = definition.get("externalParameters")
    if not isinstance(parameters, dict) or canonical_bytes(parameters) != canonical_bytes(expectations.external_parameters):
        raise ValueError("Source/model external parameters differ from approved policy")
    dependencies = definition.get("resolvedDependencies", [])
    if not isinstance(dependencies, list) or not any(
        isinstance(dependency, dict)
        and dependency.get("uri") == expectations.source_repository_uri
        and isinstance(dependency.get("digest"), dict)
        and dependency["digest"].get("gitCommit") == expectations.source_revision
        for dependency in dependencies
    ):
        raise ValueError("Source provenance does not bind the approved repository revision")
    manifest = ApplicationSchemaManifest.model_validate(
        parse_finite_json(manifest_bytes, maximum_bytes=1024 * 1024)
    )
    if (
        manifest.application_ref, manifest.environment, manifest.scope_ref, manifest.sdk_release_ref
    ) != (
        expectations.application_ref, expectations.environment,
        expectations.scope_ref, expectations.sdk_release_ref,
    ):
        raise ValueError("Attested manifest belongs to another allocated scope or SDK release")
    if manifest.source_binding.revision != expectations.source_revision:
        raise ValueError("Manifest source revision differs from verified provenance")
    if (
        manifest.source_binding.repository_ref != expectations.source_repository_ref
        or manifest.source_binding.source_policy_ref != expectations.source_policy_ref
    ):
        raise ValueError("Manifest source allocation differs from the approved source policy")
    return manifest
