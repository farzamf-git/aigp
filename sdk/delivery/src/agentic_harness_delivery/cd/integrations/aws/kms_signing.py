"""AWS KMS adapters for detached AIGP publication manifests."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from typing import Any, Protocol

_KMS_KEY_ARN = re.compile(
    r"^arn:(?:aws|aws-us-gov|aws-cn):kms:[a-z0-9-]+:[0-9]{12}:key/"
    r"(?:[0-9a-fA-F-]{36}|mrk-[0-9a-fA-F]{32})$"
)
_ALGORITHMS = frozenset({"ECDSA_SHA_256", "RSASSA_PSS_SHA_256"})


class ManifestSigner(Protocol):
    """Sign exact canonical manifest bytes."""

    @property
    def algorithm(self) -> str: ...

    @property
    def key_id(self) -> str: ...

    def sign(self, payload: bytes) -> bytes:
        """Return a detached signature over ``payload``."""


class ManifestSignatureVerifier(Protocol):
    """Verify one detached manifest signature or raise."""

    def verify(
        self,
        payload: bytes,
        *,
        signature: bytes,
        key_id: str,
        algorithm: str,
    ) -> None:
        """Verify the exact payload and trusted signing identity."""


def _kms_client(region_name: str):
    import boto3
    from botocore.config import Config

    session = boto3.Session(region_name=region_name)
    return session.client(
        "kms",
        config=Config(
            retries={"total_max_attempts": 3, "mode": "adaptive"},
            connect_timeout=5,
            read_timeout=15,
        ),
    )


def _validate_configuration(*, key_arn: str, algorithm: str) -> None:
    if _KMS_KEY_ARN.fullmatch(key_arn) is None:
        raise ValueError("release signing requires an exact asymmetric KMS key ARN")
    if algorithm not in _ALGORITHMS:
        raise ValueError(f"unsupported KMS release-signing algorithm: {algorithm}")


def _validate_key_metadata(
    client: Any,
    *,
    key_arn: str,
    algorithm: str,
) -> None:
    metadata = client.get_public_key(KeyId=key_arn)
    if metadata.get("KeyId") != key_arn:
        raise RuntimeError("KMS resolved a different release-signing key")
    if metadata.get("KeyUsage") != "SIGN_VERIFY":
        raise RuntimeError("KMS release key is not configured for SIGN_VERIFY")
    if algorithm not in metadata.get("SigningAlgorithms", ()):
        raise RuntimeError("KMS release key does not support the configured algorithm")


class AwsKmsManifestSigner:
    """Sign canonical release manifests with an asymmetric AWS KMS key."""

    def __init__(
        self,
        *,
        key_arn: str,
        region_name: str,
        algorithm: str = "ECDSA_SHA_256",
        client: Any | None = None,
        client_factory: Callable[[str], Any] = _kms_client,
    ) -> None:
        _validate_configuration(key_arn=key_arn, algorithm=algorithm)
        if not region_name.strip():
            raise ValueError("release signing requires an explicit AWS Region")
        self._key_arn = key_arn
        self._algorithm = algorithm
        self._client = client or client_factory(region_name)

    @property
    def algorithm(self) -> str:
        return self._algorithm

    @property
    def key_id(self) -> str:
        return self._key_arn

    @property
    def public_key_spki_sha256(self) -> str:
        """Return the stable fingerprint consumers pin across alias resolution."""

        metadata = self._client.get_public_key(KeyId=self._key_arn)
        if metadata.get("KeyId") != self._key_arn:
            raise RuntimeError("KMS resolved a different release-signing key")
        public_key = metadata.get("PublicKey")
        if not isinstance(public_key, bytes) or not public_key:
            raise RuntimeError("KMS returned no release-signing public key")
        return hashlib.sha256(public_key).hexdigest()

    def sign(self, payload: bytes) -> bytes:
        if not payload:
            raise RuntimeError("refusing to sign an empty release manifest")
        _validate_key_metadata(
            self._client,
            key_arn=self._key_arn,
            algorithm=self._algorithm,
        )
        response = self._client.sign(
            KeyId=self._key_arn,
            Message=hashlib.sha256(payload).digest(),
            MessageType="DIGEST",
            SigningAlgorithm=self._algorithm,
        )
        if response.get("KeyId") != self._key_arn:
            raise RuntimeError("KMS signed with an unexpected key")
        if response.get("SigningAlgorithm") != self._algorithm:
            raise RuntimeError("KMS used an unexpected signing algorithm")
        signature = response.get("Signature")
        if not isinstance(signature, bytes) or not signature:
            raise RuntimeError("KMS returned no detached release signature")
        return signature


class AwsKmsManifestVerifier:
    """Verify detached release manifests against one trusted KMS key."""

    def __init__(
        self,
        *,
        trusted_key_arn: str,
        region_name: str,
        allowed_algorithms: tuple[str, ...] = ("ECDSA_SHA_256",),
        client: Any | None = None,
        client_factory: Callable[[str], Any] = _kms_client,
    ) -> None:
        if not allowed_algorithms:
            raise ValueError("at least one KMS verification algorithm is required")
        if not region_name.strip():
            raise ValueError("release verification requires an explicit AWS Region")
        for algorithm in allowed_algorithms:
            _validate_configuration(key_arn=trusted_key_arn, algorithm=algorithm)
        self._trusted_key_arn = trusted_key_arn
        self._allowed_algorithms = frozenset(allowed_algorithms)
        self._client = client or client_factory(region_name)

    def verify(
        self,
        payload: bytes,
        *,
        signature: bytes,
        key_id: str,
        algorithm: str,
    ) -> None:
        if not payload or not signature:
            raise RuntimeError("release signature verification requires payload and signature")
        if key_id != self._trusted_key_arn:
            raise RuntimeError("release signature does not use the trusted KMS key")
        if algorithm not in self._allowed_algorithms:
            raise RuntimeError("release signature algorithm is not permitted")
        _validate_key_metadata(
            self._client,
            key_arn=self._trusted_key_arn,
            algorithm=algorithm,
        )
        response = self._client.verify(
            KeyId=self._trusted_key_arn,
            Message=hashlib.sha256(payload).digest(),
            MessageType="DIGEST",
            Signature=signature,
            SigningAlgorithm=algorithm,
        )
        if response.get("KeyId") != self._trusted_key_arn:
            raise RuntimeError("KMS verified with an unexpected key")
        if response.get("SigningAlgorithm") != algorithm:
            raise RuntimeError("KMS verified with an unexpected algorithm")
        if response.get("SignatureValid") is not True:
            raise RuntimeError("KMS release signature is invalid")


__all__ = [
    "AwsKmsManifestSigner",
    "AwsKmsManifestVerifier",
    "ManifestSignatureVerifier",
    "ManifestSigner",
]
