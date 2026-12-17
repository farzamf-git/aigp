"""Secret-free native AgentCore Private Key JWT provider configuration."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

_KEY_ARN = re.compile(r"^arn:(aws(?:-[a-z-]+)?):kms:([a-z0-9-]+):[0-9]{12}:key/([A-Za-z0-9-]+)$")
_CLAIM_NAME = re.compile(r"^[A-Za-z0-9_.:#-]{1,255}$")
_SIGNING_ALGORITHMS = {
    "RS256": "RSASSA_PKCS1_V1_5_SHA_256",
    "PS256": "RSASSA_PSS_SHA_256",
    "ES256": "ECDSA_SHA_256",
}


def _claims(values: Mapping[str, str], reserved: set[str]) -> Mapping[str, str]:
    if len(values) > 10:
        raise ValueError("Private Key JWT supports at most ten additional claims per section")
    for name, value in values.items():
        if not isinstance(name, str) or not _CLAIM_NAME.fullmatch(name):
            raise ValueError("Private Key JWT claim names must match the native bounded syntax")
        if name in reserved:
            raise ValueError("Private Key JWT cannot override service-owned reserved claims")
        if not isinstance(value, str) or not 1 <= len(value) <= 2048:
            raise ValueError("Private Key JWT claim values must be bounded nonempty strings")
    return MappingProxyType(dict(values))


@dataclass(frozen=True, slots=True)
class PrivateKeyJwtConfiguration:
    """Native KMS signing configuration; AIGP never holds or signs a private key.

    Local validation does not prove KMS policy permissions, authorization-server
    public-key registration, or successful OAuth exchange.
    """

    kms_key_arn: str
    signing_algorithm: Literal["RS256", "PS256", "ES256"]
    additional_header_claims: Mapping[str, str] = field(default_factory=dict)
    additional_payload_claims: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.kms_key_arn, str) or not _KEY_ARN.fullmatch(self.kms_key_arn):
            raise ValueError("Private Key JWT requires a full KMS key ARN, not an alias")
        if self.signing_algorithm not in _SIGNING_ALGORITHMS:
            raise ValueError("Private Key JWT requires RS256, PS256, or ES256")
        object.__setattr__(
            self, "additional_header_claims", _claims(self.additional_header_claims, {"alg", "typ"})
        )
        object.__setattr__(
            self,
            "additional_payload_claims",
            _claims(self.additional_payload_claims, {"iss", "sub", "jti", "exp", "iat", "nbf"}),
        )

    def validate_region(self, region: str) -> None:
        """Require the key and credential provider to use the exact same Region."""

        match = _KEY_ARN.fullmatch(self.kms_key_arn)
        if not region or match is None or match.group(2) != region:
            raise ValueError("Private Key JWT KMS key must be in the credential provider Region")

    def to_aws(self) -> dict[str, Any]:
        """Serialize the native provider shape without any client secret."""

        result: dict[str, Any] = {
            "privateKeySource": {"kmsKeySource": {"kmsKeyArn": self.kms_key_arn}},
            "signingAlgorithm": self.signing_algorithm,
        }
        if self.additional_header_claims:
            result["additionalHeaderClaims"] = dict(self.additional_header_claims)
        if self.additional_payload_claims:
            result["additionalPayloadClaims"] = dict(self.additional_payload_claims)
        return result

    def inspect_kms_key(
        self, client: Any, *, region: str, provider_invoked: bool = True
    ) -> dict[str, Any]:
        """Read selected-key metadata; this does not certify the key policy."""

        self.validate_region(region)
        metadata = client.describe_key(KeyId=self.kms_key_arn)["KeyMetadata"]
        key_spec = metadata.get("KeySpec")
        supported_specs = (
            {"ECC_NIST_P256"}
            if self.signing_algorithm == "ES256"
            else {"RSA_2048", "RSA_3072", "RSA_4096"}
        )
        if (
            metadata.get("Arn") != self.kms_key_arn
            or metadata.get("KeyUsage") != "SIGN_VERIFY"
            or metadata.get("KeyState") != "Enabled"
            or metadata.get("Enabled") is not True
            or key_spec not in supported_specs
            or _SIGNING_ALGORITHMS[self.signing_algorithm]
            not in metadata.get("SigningAlgorithms", ())
        ):
            raise ValueError("selected KMS key metadata is incompatible with Private Key JWT")
        return {
            "key_arn": self.kms_key_arn,
            "key_spec": key_spec,
            "signing_algorithm": self.signing_algorithm,
            "provider_invoked": provider_invoked,
            "policy_readiness_verified": False,
        }


__all__ = ["PrivateKeyJwtConfiguration"]
