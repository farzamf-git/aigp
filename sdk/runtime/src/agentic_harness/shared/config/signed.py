"""DSSE-signed compiled configuration: verify the signer, then reuse the compiled reader.

The envelope's payload is the exact ``bundle.manifest.json`` bytes. The signer
must be one of the caller's trusted key IDs (asymmetric KMS keys cannot rotate,
so rotation is a new key added to the trusted set), and the payload type must
match. Everything after the signature is :func:`load_compiled_configuration`.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from typing import Protocol

from pydantic import Field

from agentic_harness.shared.config.canonical import parse_finite_json
from agentic_harness.shared.config.compiled import (
    MAX_ARTIFACT_BYTES,
    CompiledBindingSubject,
    CompiledBundleExpectation,
    ValidatedCompiledConfiguration,
    load_compiled_configuration,
)
from agentic_harness.shared.contracts import ImmutableSchema

MANIFEST_FILENAME = "bundle.manifest.json"
SIGNING_ALGORITHM = "ECDSA_SHA_256"


class SignatureVerifier(Protocol):
    """Structural match for ``ManifestSignatureVerifier`` (delivery owns the KMS adapter)."""

    def verify(self, payload: bytes, *, signature: bytes, key_id: str, algorithm: str) -> None: ...


class EnvelopeSignature(ImmutableSchema):
    keyid: str = Field(min_length=1, max_length=2048)
    sig: str = Field(min_length=1, max_length=64 * 1024)


class SignedEnvelope(ImmutableSchema):
    payloadType: str = Field(min_length=1, max_length=256)
    payload: str = Field(min_length=1, max_length=2 * MAX_ARTIFACT_BYTES)
    signatures: tuple[EnvelopeSignature, ...] = Field(min_length=1, max_length=1)


def dsse_pae(payload_type: str, payload: bytes) -> bytes:
    """DSSE v1 pre-authentication encoding: what the signature covers."""
    encoded_type = payload_type.encode("utf-8")
    return (
        b"DSSEv1 " + str(len(encoded_type)).encode() + b" " + encoded_type
        + b" " + str(len(payload)).encode() + b" " + payload
    )


def sign_envelope(payload: bytes, *, payload_type: str, signer) -> bytes:
    """Return canonical envelope bytes; ``signer`` is a ``ManifestSigner``."""
    if signer.algorithm != SIGNING_ALGORITHM:
        raise ValueError("signed configuration requires ECDSA_SHA_256")
    signature = signer.sign(dsse_pae(payload_type, payload))
    envelope = SignedEnvelope(
        payloadType=payload_type,
        payload=base64.b64encode(payload).decode(),
        signatures=(EnvelopeSignature(keyid=signer.key_id, sig=base64.b64encode(signature).decode()),),
    )
    return envelope.model_dump_json().encode()


def load_signed_compiled_configuration[SettingsT](
    envelope: bytes,
    files: Mapping[str, bytes],
    *,
    payload_type: str,
    verifiers: Mapping[str, SignatureVerifier],
    expected: CompiledBundleExpectation,
    settings_validator: Callable[[dict], SettingsT],
    binding_validator: Callable[[CompiledBindingSubject, dict, tuple[dict, ...]], None],
) -> ValidatedCompiledConfiguration[SettingsT]:
    """Refuse a wrong payload type or an untrusted key, then verify like any compiled bundle."""
    if not verifiers:
        raise ValueError("At least one trusted signing key is required")
    if MANIFEST_FILENAME in files:
        raise ValueError("The signed manifest comes only from the envelope")
    parsed = SignedEnvelope.model_validate(parse_finite_json(envelope, maximum_bytes=3 * MAX_ARTIFACT_BYTES))
    if parsed.payloadType != payload_type:
        raise ValueError("Signed configuration has an unexpected payload type")
    (signature,) = parsed.signatures
    verifier = verifiers.get(signature.keyid)
    if verifier is None:
        raise ValueError("Signed configuration uses a key outside the trusted set")
    try:
        payload = base64.b64decode(parsed.payload, validate=True)
        raw_signature = base64.b64decode(signature.sig, validate=True)
    except ValueError as error:
        raise ValueError("Signed configuration encoding is invalid") from error
    verifier.verify(
        dsse_pae(parsed.payloadType, payload),
        signature=raw_signature, key_id=signature.keyid, algorithm=SIGNING_ALGORITHM,
    )
    return load_compiled_configuration(
        {**files, MANIFEST_FILENAME: payload}, expected=expected,
        settings_validator=settings_validator, binding_validator=binding_validator,
    )


__all__ = [
    "EnvelopeSignature",
    "SignatureVerifier",
    "SignedEnvelope",
    "dsse_pae",
    "load_signed_compiled_configuration",
    "sign_envelope",
]
