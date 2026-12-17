"""Gateway-owned routing-boundary and quota configuration contracts."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.shared.config.base import ConfigModel


class BaseGatewayConfig(ConfigModel):
    """Portable AgentCore Gateway routing and policy controls."""

    enabled: bool = False
    gateway_url: str | None = None
    inference_endpoint: str | None = None
    policy_engine_arn: str | None = None
    gateway_arn: str | None = None
    workload_identity_directory_arn: str | None = None
    gateway_workload_identity_arn: str | None = None
    temporal_policy_enabled: bool = False
    session_budget_enabled: bool = True
    session_budget_backend: str = Field(
        default="native",
        pattern=r"^(native|host)$",
        description=(
            "Single enforcement owner for session budgets. Use native when the "
            "AgentCore action schema supports temporal aggregates; use host for "
            "authoritative durable-history enforcement when it does not."
        ),
    )
    session_budget_window: str = Field(default="1h", pattern=r"^[1-9][0-9]{0,3}[mh]$")
    session_decision_updates: int = Field(default=3, ge=1, le=100)
    policy_engine_mode: str = Field(default="LOG_ONLY", pattern=r"^(LOG_ONLY|ENFORCE)$")
    policy_principal_id_patterns: list[str] = Field(default_factory=list)
    rate_limits_enabled: bool = True
    rate_limit_user_dimension: str = Field(
        default="$.context.iam.sourceIdentity",
        pattern=(
            r"^(\$\.context\.iam\.sourceIdentity|"
            r"\$\.context\.jwt\.[A-Za-z_][A-Za-z0-9_.-]{0,61}[A-Za-z0-9_])$"
        ),
    )
    rate_limit_user_dimension_trusted: bool = False
    target_requests_per_minute: float = Field(default=600, gt=0, le=10_000_000)
    target_tokens_per_minute: float = Field(default=500_000, gt=0, le=10_000_000)
    agent_requests_per_minute: float = Field(default=180, gt=0, le=10_000_000)
    agent_tokens_per_minute: float = Field(default=200_000, gt=0, le=10_000_000)
    user_requests_per_minute: float = Field(default=120, gt=0, le=10_000_000)
    user_tokens_per_minute: float = Field(default=100_000, gt=0, le=10_000_000)
    request_interceptor_arn: str | None = None
    response_interceptor_arn: str | None = None
    interceptor_pass_request_headers: bool = False
    agentic_document_buckets: list[str] = Field(default_factory=list)


__all__ = ["BaseGatewayConfig"]
