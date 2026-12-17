"""Verify a Build-signed hook-up kit before any stage runs (plan WP EXE-1).

One check path for the DSSE signature (the ``attestations.py`` and ``approved_adapters.py``
rules): the envelope signs the exact kit JSON bytes, each artifact type has its own KMS key
(the kit key is never the Control bundle key, T5), the kit names the key that signed it, the
digest matches the pin the stage approved, and every artifact's bytes match the kit digest.
Signature cryptography stays behind the ``SignatureVerifier`` port (KMS ``Verify`` in AWS).
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping

from agentic_harness.shared.config.canonical import parse_finite_json
from agentic_harness.shared.config.compiled import MAX_ARTIFACT_BYTES
from agentic_harness.shared.config.signed import (
    SIGNING_ALGORITHM,
    SignatureVerifier,
    SignedEnvelope,
    dsse_pae,
)
from agentic_harness_delivery.deployment.hookup_kit import KIT_PAYLOAD_TYPE, HookupKit

KIT_ARTIFACT_TYPE = "hookup-kit"


class KitVerificationError(ValueError):
    """The kit failed signature, key, pin or artifact verification; nothing may run."""


def verify_kit(
    envelope: bytes,
    *,
    key_by_artifact_type: Mapping[str, str],
    verifiers: Mapping[str, SignatureVerifier],
    artifacts: Mapping[str, bytes] | None = None,
    pinned_digest: str | None = None,
) -> HookupKit:
    """Return the kit only if every check passes; refuse on the first failure."""
    keys = tuple(key_by_artifact_type.values())
    if len(keys) != len(set(keys)):
        raise KitVerificationError("each artifact type needs its own signing key")
    kit_key = key_by_artifact_type.get(KIT_ARTIFACT_TYPE)
    if kit_key is None or kit_key not in verifiers:
        raise KitVerificationError("no trusted hook-up kit key is configured")
    try:
        parsed = SignedEnvelope.model_validate(parse_finite_json(envelope, maximum_bytes=3 * MAX_ARTIFACT_BYTES))
        payload = base64.b64decode(parsed.payload, validate=True)
        (signature,) = parsed.signatures
        raw_signature = base64.b64decode(signature.sig, validate=True)
    except ValueError as error:
        raise KitVerificationError("the kit envelope is malformed") from error
    if parsed.payloadType != KIT_PAYLOAD_TYPE:
        raise KitVerificationError("the envelope is not a hook-up kit")
    if signature.keyid != kit_key:
        raise KitVerificationError("the kit is signed by a key outside its artifact type")
    try:
        verifiers[kit_key].verify(dsse_pae(parsed.payloadType, payload), signature=raw_signature,
                                  key_id=kit_key, algorithm=SIGNING_ALGORITHM)
    except Exception as error:  # the port raises its own provider error; all of them refuse
        raise KitVerificationError("the kit signature did not verify") from error
    try:
        kit = HookupKit.model_validate(parse_finite_json(payload, maximum_bytes=MAX_ARTIFACT_BYTES))
    except ValueError as error:
        raise KitVerificationError("the signed payload is not a valid hook-up kit") from error
    if kit.signing_key_ref != kit_key:
        raise KitVerificationError("the kit names another signing key than the one that signed it")
    if pinned_digest is not None and kit.digest != pinned_digest:
        raise KitVerificationError("the kit digest differs from the approved pin")
    for item in kit.artifacts if artifacts is not None else ():
        content = artifacts.get(item.name)
        if content is None or "sha256:" + hashlib.sha256(content).hexdigest() != item.digest:
            raise KitVerificationError(f"artifact {item.name} is missing or differs from its kit digest")
    return kit


__all__ = ["KIT_ARTIFACT_TYPE", "KIT_PAYLOAD_TYPE", "KitVerificationError", "verify_kit"]
