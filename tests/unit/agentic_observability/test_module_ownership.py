"""Ownership, compatibility, and configuration tests for Observability."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

import agentic_harness.shared.observability as observability
from agentic_harness.shared.config.features import (
    BaseAuditObservabilityConfig as LegacyAuditConfig,
)
from agentic_harness.shared.config.features import BaseAwsObservabilityConfig as LegacyAwsConfig
from agentic_harness.shared.config.features import (
    BaseJourneyObservabilityConfig as LegacyJourneyConfig,
)
from agentic_harness.shared.config.features import BaseLogObservabilityConfig as LegacyLogConfig
from agentic_harness.shared.config.features import (
    BaseMetricObservabilityConfig as LegacyMetricConfig,
)
from agentic_harness.shared.config.features import BaseObservabilityConfig as LegacyConfig
from agentic_harness.shared.config.features import (
    BaseTracingObservabilityConfig as LegacyTracingConfig,
)
from agentic_harness.shared.observability import config
from agentic_harness.shared.observability.aws import (
    AwsObservabilityTopologySpec as LegacyAwsTopology,
)
from agentic_harness.shared.observability.events import (
    CanonicalEventName as LegacyCanonicalEventName,
)
from agentic_harness.shared.observability.evidence.catalog import CanonicalEventName
from agentic_harness.shared.observability.instrumentation.models import OperationDefinition
from agentic_harness.shared.observability.integrations.aws import (
    AwsObservabilityTopologySpec,
    lambda_adot_environment,
)
from agentic_harness.shared.observability.integrations.opentelemetry import (
    TelemetryFlushError,
    flush_traces,
)
from agentic_harness.shared.observability.models import (
    OperationDefinition as LegacyOperationDefinition,
)

SOURCE = (
    Path(__file__).resolve().parents[3]
    / "blueprints"
    / "shared"
    / "observability"
    / "src"
    / "agentic_harness.shared.observability"
)

CONFIG_EXPORTS = {
    "BaseAuditObservabilityConfig",
    "BaseAwsObservabilityConfig",
    "BaseJourneyObservabilityConfig",
    "BaseLogObservabilityConfig",
    "BaseMetricObservabilityConfig",
    "BaseObservabilityConfig",
    "BaseTracingObservabilityConfig",
}


def test_owner_local_config_exports_are_exact_and_public() -> None:
    assert set(config.__all__) == CONFIG_EXPORTS
    for name in CONFIG_EXPORTS:
        assert getattr(observability, name) is getattr(config, name)


@pytest.mark.parametrize(
    ("owner", "legacy"),
    [
        (config.BaseJourneyObservabilityConfig, LegacyJourneyConfig),
        (config.BaseTracingObservabilityConfig, LegacyTracingConfig),
        (config.BaseLogObservabilityConfig, LegacyLogConfig),
        (config.BaseMetricObservabilityConfig, LegacyMetricConfig),
        (config.BaseAuditObservabilityConfig, LegacyAuditConfig),
        (config.BaseAwsObservabilityConfig, LegacyAwsConfig),
        (config.BaseObservabilityConfig, LegacyConfig),
    ],
)
def test_owner_local_config_preserves_legacy_defaults(owner: type, legacy: type) -> None:
    assert owner().model_dump() == legacy().model_dump()


def test_owner_local_config_preserves_validation() -> None:
    with pytest.raises(ValidationError, match="complete observability"):
        config.BaseObservabilityConfig(
            profile="complete",
            tracing={"head_sample_ratio": 0.5},
        )
    with pytest.raises(ValidationError, match="monitoring_account_id"):
        config.BaseAwsObservabilityConfig(oam_enabled=True)


def test_old_flat_modules_are_identity_preserving_facades() -> None:
    assert LegacyOperationDefinition is OperationDefinition
    assert LegacyCanonicalEventName is CanonicalEventName
    assert LegacyAwsTopology is AwsObservabilityTopologySpec


def test_provider_neutral_owners_do_not_import_aws_or_application_code() -> None:
    neutral_roots = (
        SOURCE / "instrumentation",
        SOURCE / "context",
        SOURCE / "evidence",
    )
    forbidden = {
        "app",
        "boto3",
        "botocore",
        "configs",
        "deploy",
        "agentic_harness.shared.identity",
    }
    violations: list[tuple[str, str]] = []
    for root in neutral_roots:
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = (alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = (node.module,)
                else:
                    continue
                for name in names:
                    if name.split(".", maxsplit=1)[0] in forbidden:
                        violations.append((str(path.relative_to(SOURCE)), name))
    assert violations == []


def test_aws_integration_is_declarative() -> None:
    forbidden = {"boto3", "botocore"}
    imports: set[str] = set()
    for path in (SOURCE / "integrations" / "aws").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".", maxsplit=1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".", maxsplit=1)[0])
    assert imports.isdisjoint(forbidden)


def test_lambda_adot_environment_is_trace_only_and_xray_compatible() -> None:
    environment = lambda_adot_environment("review-api")

    assert environment == {
        "AGENT_OBSERVABILITY_ENABLED": "true",
        "AGENTIC_TELEMETRY_FLUSH_REQUIRED": "true",
        "AGENTIC_TELEMETRY_FLUSH_TIMEOUT_MILLIS": "45000",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_TRACES_TIMEOUT": "45",
        "OTEL_LOGS_EXPORTER": "none",
        "OTEL_METRICS_EXPORTER": "none",
        "OTEL_PROPAGATORS": "xray,tracecontext,baggage",
        "OTEL_SERVICE_NAME": "review-api",
        "OTEL_TRACES_EXPORTER": "otlp",
    }


def test_lambda_adot_environment_validates_flush_timeout() -> None:
    with pytest.raises(ValueError, match="flush_timeout_seconds"):
        lambda_adot_environment("review-api", flush_timeout_seconds=0)


def test_explicit_trace_flush_uses_installed_provider(monkeypatch) -> None:
    calls: list[int] = []

    class Provider:
        def force_flush(self, *, timeout_millis: int) -> bool:
            calls.append(timeout_millis)
            return True

    monkeypatch.setattr("opentelemetry.trace.get_tracer_provider", lambda: Provider())

    assert flush_traces(timeout_millis=12_345, required=True)
    assert calls == [12_345]


def test_required_trace_flush_rejects_timeout(monkeypatch) -> None:
    class Provider:
        def force_flush(self, *, timeout_millis: int) -> bool:
            assert timeout_millis == 1
            return False

    monkeypatch.setattr("opentelemetry.trace.get_tracer_provider", lambda: Provider())

    with pytest.raises(TelemetryFlushError, match="delivery deadline"):
        flush_traces(timeout_millis=1, required=True)
