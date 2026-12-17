"""Lazy, injectable AWS client construction for Identity adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AwsClientOptions:
    """Bounded retry/timeout and endpoint settings for identity control calls."""

    region_name: str | None = None
    endpoint_url: str | None = None
    connect_timeout_seconds: float = 3.0
    read_timeout_seconds: float = 5.0
    total_max_attempts: int = 3
    retry_mode: str = "standard"
    max_pool_connections: int = 20

    def _config(self):
        from botocore.config import Config

        return Config(
            retries={
                "total_max_attempts": self.total_max_attempts,
                "mode": self.retry_mode,
            },
            connect_timeout=self.connect_timeout_seconds,
            read_timeout=self.read_timeout_seconds,
            max_pool_connections=self.max_pool_connections,
            user_agent_appid="agentic-identity",
        )

    def _kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"config": self._config()}
        if self.region_name:
            kwargs["region_name"] = self.region_name
        if self.endpoint_url:
            kwargs["endpoint_url"] = self.endpoint_url
        return kwargs

    def client(self, service_name: str, *, session=None):
        """Create one configured client through an injected or ambient session."""
        if session is None:
            import boto3

            session = boto3.Session()
        return session.client(service_name, **self._kwargs())

    def resource(self, service_name: str, *, session=None):
        """Create one configured resource through an injected or ambient session."""
        if session is None:
            import boto3

            session = boto3.Session()
        return session.resource(service_name, **self._kwargs())
