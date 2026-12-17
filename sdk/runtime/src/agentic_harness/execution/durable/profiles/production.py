"""Fail-closed production Durable profile."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.durable.config import BaseDurableConfig, BaseTemporalConfig
from agentic_harness.execution.durable.errors import ProductionProfileError
from agentic_harness.execution.durable.integrations import (
    AuthorityGate,
    DurableEvidenceSink,
    TransitionProvider,
)
from agentic_harness.execution.durable.replay import PermitAllAuthorityGate


def validate_production_config(
    durable: BaseDurableConfig,
    temporal: BaseTemporalConfig,
) -> None:
    """Reject disabled, local, plaintext, or unversioned production settings."""

    failures: list[str] = []
    if not durable.enabled:
        failures.append("durable execution must be enabled")
    if durable.backend != "temporal":
        failures.append("production backend must be temporal")
    if not durable.resume_enabled:
        failures.append("resume must be enabled")
    if not temporal.tls_enabled:
        failures.append("Temporal mTLS must be enabled")
    required_tls = {
        "server_ca_secret": temporal.server_ca_secret,
        "client_cert_secret": temporal.client_cert_secret,
        "client_key_secret": temporal.client_key_secret,
        "tls_server_name": temporal.tls_server_name,
    }
    failures.extend(f"{name} is required" for name, value in required_tls.items() if not value)
    if not temporal.codec_enabled or not temporal.codec_key_secret:
        failures.append("Temporal payload encryption must be configured")
    if not temporal.failure_payload_encryption_enabled:
        failures.append("Temporal failure payload encryption must be enabled")
    if not temporal.auth_token_secret:
        failures.append("Temporal authorizer token secret is required")
    if not temporal.worker_deployment_name or not temporal.worker_build_id:
        failures.append("Temporal Worker Versioning identity is required")
    if temporal.activity_heartbeat_interval_seconds >= temporal.activity_heartbeat_seconds:
        failures.append("activity heartbeat interval must be shorter than heartbeat timeout")
    if temporal.activity_timeout_seconds > temporal.activity_schedule_to_close_seconds:
        failures.append("activity start-to-close cannot exceed schedule-to-close")
    if failures:
        raise ProductionProfileError("invalid production Durable profile: " + "; ".join(failures))


@dataclass(frozen=True, slots=True)
class ProductionProfile:
    """Required externally owned controls for production coordination."""

    transitions: TransitionProvider
    authority: AuthorityGate
    evidence_sink: DurableEvidenceSink

    def validate(
        self,
        durable: BaseDurableConfig,
        temporal: BaseTemporalConfig,
    ) -> None:
        validate_production_config(durable, temporal)
        if isinstance(self.authority, PermitAllAuthorityGate):
            raise ProductionProfileError("production requires an identity/policy authority adapter")
        if self.evidence_sink is None:
            raise ProductionProfileError("production requires an observability evidence sink")


__all__ = ["ProductionProfile", "validate_production_config"]
