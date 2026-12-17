"""Temporal payload encryption and mTLS assembly."""

from __future__ import annotations

import base64

from agentic_harness.shared.config import AwsEnvironment, as_region, resolve_secret

_ENCODING = b"binary/encrypted"
_METADATA_ENCODING_KEY = "encoding"


def tls_config(
    region: str | AwsEnvironment,
    *,
    server_ca_secret: str | None = None,
    client_cert_secret: str | None = None,
    client_key_secret: str | None = None,
    server_name: str | None = None,
):
    """Build Temporal TLS config from secret references, or ``None`` for dev."""

    region = as_region(region)
    if not (server_ca_secret or client_cert_secret or client_key_secret):
        return None
    from temporalio.service import TLSConfig

    def _pem(secret_id: str | None) -> bytes | None:
        if not secret_id:
            return None
        value = resolve_secret(secret_id, region)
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
    """Resolve and validate a base64-encoded AES-256 key."""

    raw_b64 = resolve_secret(codec_key_secret, as_region(region))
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


def rpc_metadata(
    region: str | AwsEnvironment,
    *,
    auth_token_secret: str | None = None,
) -> dict:
    if not auth_token_secret:
        return {}
    token = resolve_secret(auth_token_secret, as_region(region)) or ""
    if not token:
        return {}
    if not token.lower().startswith("bearer "):
        token = f"Bearer {token}"
    return {"authorization": token}


class EncryptionCodec:
    """AES-256-GCM Temporal payload codec with a fresh nonce per payload."""

    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("EncryptionCodec requires a 32-byte AES-256 key")
        self._key = key

    async def encode(self, payloads):
        import os

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from temporalio.api.common.v1 import Payload

        aes = AESGCM(self._key)
        encoded = []
        for payload in payloads:
            nonce = os.urandom(12)
            ciphertext = aes.encrypt(
                nonce,
                payload.SerializeToString(),
                None,
            )
            encoded.append(
                Payload(
                    metadata={_METADATA_ENCODING_KEY: _ENCODING},
                    data=nonce + ciphertext,
                )
            )
        return encoded

    async def decode(self, payloads):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from temporalio.api.common.v1 import Payload

        aes = AESGCM(self._key)
        decoded = []
        for payload in payloads:
            if payload.metadata.get(_METADATA_ENCODING_KEY) != _ENCODING:
                decoded.append(payload)
                continue
            nonce, ciphertext = payload.data[:12], payload.data[12:]
            restored = Payload()
            restored.ParseFromString(aes.decrypt(nonce, ciphertext, None))
            decoded.append(restored)
        return decoded


__all__ = [
    "EncryptionCodec",
    "data_converter",
    "encryption_codec",
    "resolve_aes_key",
    "rpc_metadata",
    "tls_config",
]
