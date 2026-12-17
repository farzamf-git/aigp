"""Durable-owned backend-neutral and Temporal configuration contracts."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.config.base import ConfigModel


class BaseDurableConfig(ConfigModel):
    """Portable checkpoint/replay and backend-selection settings."""

    enabled: bool = False
    backend: str = Field(default="inprocess", pattern=r"^(inprocess|temporal)$")
    max_phase_attempts: int = Field(default=3, ge=1, le=100)
    resume_enabled: bool = True
    lease_seconds: int = Field(default=60, ge=1, le=86_400)
    production_profile: bool = False


class BaseTemporalConfig(ConfigModel):
    """Portable Temporal connection and security configuration."""

    address: str = "localhost:7233"
    namespace: str = "default"
    task_queue: str = "agentic-pipeline"
    workflow_name: str = "AgenticPipelineWorkflow"
    activity_timeout_seconds: int = 600
    activity_schedule_to_close_seconds: int = 900
    activity_heartbeat_seconds: int = 60
    activity_heartbeat_interval_seconds: int = 20
    workflow_execution_timeout_seconds: int = 3600
    max_retry_attempts: int = 3
    max_concurrent_activities: int = 10
    tls_enabled: bool = False
    tls_server_name: str | None = None
    server_ca_secret: str | None = None
    client_cert_secret: str | None = None
    client_key_secret: str | None = None
    codec_enabled: bool = False
    codec_kms_key_id: str | None = None
    codec_key_secret: str | None = None
    worker_ecr_repo: str = "agentic-temporal-worker"
    frontend_authorization_mode: str = Field(
        default="mtls_only",
        pattern=r"^(mtls_only|jwt)$",
    )
    auth_token_secret: str | None = None
    workflow_id_conflict_policy: str = Field(
        default="fail",
        pattern=r"^(fail|use_existing|terminate_existing)$",
    )
    workflow_id_reuse_policy: str = Field(
        default="allow_duplicate_failed_only",
        pattern=r"^(allow_duplicate|allow_duplicate_failed_only|reject_duplicate)$",
    )
    worker_deployment_name: str | None = None
    worker_build_id: str | None = None
    failure_payload_encryption_enabled: bool = False


__all__ = ["BaseDurableConfig", "BaseTemporalConfig"]
