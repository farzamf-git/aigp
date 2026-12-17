"""Explicit OpenTelemetry lifecycle hooks for host-owned runtimes."""

from __future__ import annotations


class TelemetryFlushError(RuntimeError):
    """Raised when a host requires trace delivery but flushing cannot complete."""


def flush_traces(
    *,
    timeout_millis: int = 10_000,
    required: bool = False,
) -> bool:
    """Flush the installed tracer provider without owning its configuration.

    Short-lived and freeze-prone hosts, including Lambda Web Adapter
    applications, should call this after a critical asynchronous boundary and
    before returning control to the runtime. The host still owns provider,
    processor, exporter, and collector configuration.
    """

    if timeout_millis <= 0:
        raise ValueError("timeout_millis must be positive")
    try:
        from opentelemetry import trace  # type: ignore
    except Exception as exc:  # noqa: BLE001 - OpenTelemetry remains optional.
        if required:
            raise TelemetryFlushError("OpenTelemetry trace API is unavailable") from exc
        return False

    provider = trace.get_tracer_provider()
    force_flush = getattr(provider, "force_flush", None)
    if not callable(force_flush):
        if required:
            raise TelemetryFlushError("installed tracer provider does not support force_flush")
        return False
    try:
        completed = force_flush(timeout_millis=timeout_millis)
    except Exception as exc:  # noqa: BLE001 - normalize provider-specific failures.
        if required:
            raise TelemetryFlushError("trace flush failed") from exc
        return False
    if completed is False:
        if required:
            raise TelemetryFlushError("trace flush exceeded its delivery deadline")
        return False
    return True


__all__ = ["TelemetryFlushError", "flush_traces"]
