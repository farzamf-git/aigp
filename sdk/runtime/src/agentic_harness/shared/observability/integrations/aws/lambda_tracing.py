"""Environment contract for Lambda Web Adapter plus an ADOT embedded agent."""

from __future__ import annotations

from types import MappingProxyType

LAMBDA_ADOT_OTLP_ENDPOINT = "http://localhost:4318"
LAMBDA_ADOT_FLUSH_TIMEOUT_SECONDS = 45


def lambda_adot_environment(
    service_name: str,
    *,
    endpoint: str = LAMBDA_ADOT_OTLP_ENDPOINT,
    flush_timeout_seconds: int = LAMBDA_ADOT_FLUSH_TIMEOUT_SECONDS,
) -> dict[str, str]:
    """Return trace-only OTLP settings for an in-image ADOT embedded agent.

    The timeout is deliberately longer than a typical collector retry window,
    allowing a Lambda Web Adapter host to explicitly flush before the execution
    environment is frozen.
    """

    if not service_name.strip():
        raise ValueError("service_name must be non-empty")
    if not endpoint.startswith(("http://", "https://")):
        raise ValueError("endpoint must be an HTTP(S) OTLP endpoint")
    if flush_timeout_seconds <= 0:
        raise ValueError("flush_timeout_seconds must be positive")
    return {
        "AGENT_OBSERVABILITY_ENABLED": "true",
        "AGENTIC_TELEMETRY_FLUSH_REQUIRED": "true",
        "AGENTIC_TELEMETRY_FLUSH_TIMEOUT_MILLIS": str(flush_timeout_seconds * 1000),
        "OTEL_EXPORTER_OTLP_ENDPOINT": endpoint,
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_TRACES_TIMEOUT": str(flush_timeout_seconds),
        "OTEL_LOGS_EXPORTER": "none",
        "OTEL_METRICS_EXPORTER": "none",
        "OTEL_PROPAGATORS": "xray,tracecontext,baggage",
        "OTEL_SERVICE_NAME": service_name,
        "OTEL_TRACES_EXPORTER": "otlp",
    }


LAMBDA_ADOT_REQUIRED_ENV = MappingProxyType(lambda_adot_environment("replace-at-deployment"))

__all__ = [
    "LAMBDA_ADOT_FLUSH_TIMEOUT_SECONDS",
    "LAMBDA_ADOT_OTLP_ENDPOINT",
    "LAMBDA_ADOT_REQUIRED_ENV",
    "lambda_adot_environment",
]
