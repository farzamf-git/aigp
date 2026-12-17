"""Configuration adapter for Temporal connection options."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.durable.config import BaseTemporalConfig


@dataclass(frozen=True, slots=True)
class TemporalConnectOptions:
    server_ca_secret: str | None
    client_cert_secret: str | None
    client_key_secret: str | None
    server_name: str | None
    codec_key_secret: str | None
    auth_token_secret: str | None

    @classmethod
    def from_config(
        cls,
        config: BaseTemporalConfig,
    ) -> TemporalConnectOptions:
        return cls(
            server_ca_secret=config.server_ca_secret,
            client_cert_secret=config.client_cert_secret,
            client_key_secret=config.client_key_secret,
            server_name=config.tls_server_name,
            codec_key_secret=config.codec_key_secret,
            auth_token_secret=config.auth_token_secret,
        )

    def as_kwargs(self) -> dict[str, str | None]:
        return {
            "server_ca_secret": self.server_ca_secret,
            "client_cert_secret": self.client_cert_secret,
            "client_key_secret": self.client_key_secret,
            "server_name": self.server_name,
            "codec_key_secret": self.codec_key_secret,
            "auth_token_secret": self.auth_token_secret,
        }


__all__ = ["TemporalConnectOptions"]
