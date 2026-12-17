"""Legacy patchable security seam backed by canonical Temporal primitives."""

from __future__ import annotations

import base64
import re

from agentic_harness.execution.durable.backends.temporal import security as _canonical_security
from agentic_harness.execution.durable.backends.temporal.security import EncryptionCodec
from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness.shared.config import resolve_secret as _default_resolve_secret

resolve_secret = _default_resolve_secret


def _secret(secret_id: str, region: str) -> str | None:
    """Honor monkeypatches on either the legacy or canonical compatibility seam."""

    resolver = (
        resolve_secret
        if resolve_secret is not _default_resolve_secret
        else _canonical_security.resolve_secret
    )
    return resolver(secret_id, region)


def tls_config(
    region: str | AwsEnvironment,
    *,
    server_ca_secret: str | None = None,
    client_cert_secret: str | None = None,
    client_key_secret: str | None = None,
    server_name: str | None = None,
):
    """Compatibility builder retaining the patchable ``resolve_secret`` seam."""

    region = as_region(region)
    if not (server_ca_secret or client_cert_secret or client_key_secret):
        return None
    from temporalio.service import TLSConfig

    def _pem(secret_id: str | None) -> bytes | None:
        if not secret_id:
            return None
        value = _secret(secret_id, region)
        return value.encode() if value else None

    return TLSConfig(
        server_root_ca_cert=_pem(server_ca_secret),
        client_cert=_pem(client_cert_secret),
        client_private_key=_pem(client_key_secret),
        domain=server_name,
    )


def resolve_aes_key(
    region: str | AwsEnvironment,
    codec_key_secret: str,
) -> bytes:
    raw_b64 = _secret(codec_key_secret, as_region(region))
    if not raw_b64:
        raise ValueError(f"codec key secret {codec_key_secret!r} not resolvable")
    raw = base64.b64decode(raw_b64)
    if len(raw) != 32:
        raise ValueError("codec key must be 32 bytes (AES-256)")
    return raw


def encryption_codec(
    region: str | AwsEnvironment,
    codec_key_secret: str | None,
):
    if not codec_key_secret:
        return None
    return EncryptionCodec(resolve_aes_key(region, codec_key_secret))


def data_converter(
    region: str | AwsEnvironment,
    codec_key_secret: str | None,
):
    codec = encryption_codec(region, codec_key_secret)
    if codec is None:
        return None
    import dataclasses

    from temporalio.converter import default as default_converter

    return dataclasses.replace(default_converter(), payload_codec=codec)


def resolve_pinned_aes_key(*, client, secret_arn: str, version_id: str) -> bytes:
    """Resolve an approved historical key version without an AWSCURRENT fallback."""
    if (not re.fullmatch(r"arn:[a-z0-9-]+:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[^\s]+", secret_arn)
            or not re.fullmatch(r"[A-Za-z0-9-]{32,64}", version_id)):
        raise ValueError("approved codec secret ARN and exact version are required")
    response = client.get_secret_value(SecretId=secret_arn, VersionId=version_id)
    if response.get("ARN") != secret_arn or response.get("VersionId") != version_id:
        raise ValueError("codec secret version read-back differs from approved binding")
    raw_b64 = response.get("SecretString")
    if not isinstance(raw_b64, str):
        raise ValueError("codec key must be a base64 SecretString")
    raw = base64.b64decode(raw_b64, validate=True)
    if len(raw) != 32:
        raise ValueError("codec key must be 32 bytes (AES-256)")
    return raw


def pinned_data_converter(*, client, secret_arn: str, version_id: str):
    """Use the same pinned generation on starter, worker and recovery readers."""
    import dataclasses

    from temporalio.converter import default as default_converter
    codec = EncryptionCodec(resolve_pinned_aes_key(client=client, secret_arn=secret_arn, version_id=version_id))
    return dataclasses.replace(default_converter(), payload_codec=codec)


def rpc_metadata(
    region: str | AwsEnvironment,
    *,
    auth_token_secret: str | None = None,
) -> dict:
    if not auth_token_secret:
        return {}
    token = _secret(auth_token_secret, as_region(region)) or ""
    if not token:
        return {}
    if not token.lower().startswith("bearer "):
        token = f"Bearer {token}"
    return {"authorization": token}


__all__ = [
    "EncryptionCodec",
    "data_converter",
    "encryption_codec",
    "resolve_aes_key",
    "resolve_pinned_aes_key",
    "pinned_data_converter",
    "resolve_secret",
    "rpc_metadata",
    "tls_config",
]
