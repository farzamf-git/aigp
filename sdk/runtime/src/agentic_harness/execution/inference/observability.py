"""Default observability seams backed by ``agentic_harness.shared.observability``.

``route_converse`` takes observability as injected seams (``span`` / ``on_event``
/ ``on_token_metric``) so it stays exporter-neutral and testable. When a caller
does not supply them, these defaults wire the engine to the reusable
``agentic_harness.shared.observability`` instrumentation so a consumer gets spans, events, and
token metrics out of the box — without depending on any application's facade.

An application that has its own observability facade (e.g. the consumer app's
``app.observability``) keeps injecting it; injected seams always win over these
defaults.

Everything is fail-open and lazy: ``agentic_harness.shared.observability`` and its OTel API are
imported on first use, and any instrumentation error is swallowed so telemetry
never breaks a model call. Without an OpenTelemetry SDK/provider installed the
underlying instrumentation is a no-op.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)

# OTel instrument names for token counters emitted by the default seam.
_TOKEN_METRIC = "agentic.inference.llm.tokens"
_CACHE_READ_TOKEN_METRIC = "agentic.inference.llm.cache_read_tokens"
_CACHE_WRITE_TOKEN_METRIC = "agentic.inference.llm.cache_write_tokens"
_SCOPE = "agentic_harness.execution.inference"


@lru_cache(maxsize=1)
def _token_metric_definitions():
    """Cached counter definitions allowing model + route dimensions."""

    try:
        from agentic_harness.shared.observability import MetricDefinition, MetricKind

        dimensions = frozenset({"model", "route"})
        return (
            MetricDefinition(
                name=_TOKEN_METRIC,
                kind=MetricKind.COUNTER,
                unit="{token}",
                description="Total LLM tokens processed by a Converse call",
                allowed_dimensions=dimensions,
            ),
            MetricDefinition(
                name=_CACHE_READ_TOKEN_METRIC,
                kind=MetricKind.COUNTER,
                unit="{token}",
                description="Prompt tokens served from provider cache",
                allowed_dimensions=dimensions,
            ),
            MetricDefinition(
                name=_CACHE_WRITE_TOKEN_METRIC,
                kind=MetricKind.COUNTER,
                unit="{token}",
                description="Prompt tokens written to provider cache",
                allowed_dimensions=dimensions,
            ),
        )
    except Exception:  # noqa: BLE001
        return ()


@lru_cache(maxsize=1)
def _instrumentation():
    """Return a cached ``agentic_harness.shared.observability`` instrumentation for this scope.

    Returns ``None`` if ``agentic_harness.shared.observability`` is unavailable, so the default
    seams degrade to no-ops rather than raising.
    """
    try:
        from agentic_harness.shared.observability import instrumentation

        return instrumentation(_SCOPE)
    except Exception:  # noqa: BLE001 - telemetry must never break inference.
        logger.debug(
            "agentic_harness.shared.observability unavailable; default seams are no-ops",
            exc_info=True,
        )
        return None


def default_span(name: str, **attributes: Any):
    """Default ``span`` seam: an ``agentic_harness.shared.observability`` operation span.

    Returns a context manager. Falls back to a null context if instrumentation is
    unavailable or errors while starting.
    """
    inst = _instrumentation()
    if inst is None:
        return nullcontext()

    @contextmanager
    def _cm() -> Iterator[Any]:
        try:
            span_cm = inst.span(name, attributes=attributes)
        except Exception:  # noqa: BLE001 - never break the caller on telemetry.
            logger.debug("default inference span failed", exc_info=True)
            yield None
            return

        try:
            span = span_cm.__enter__()
        except Exception:  # noqa: BLE001 - telemetry start remains fail-open.
            logger.debug("default inference span start failed", exc_info=True)
            yield None
            return

        try:
            yield span
        except BaseException as caller_error:
            try:
                suppressed = span_cm.__exit__(
                    type(caller_error),
                    caller_error,
                    caller_error.__traceback__,
                )
            except Exception:  # noqa: BLE001 - preserve the caller's failure.
                logger.debug("default inference span exit failed", exc_info=True)
                suppressed = False
            if not suppressed:
                raise
        else:
            try:
                span_cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001 - telemetry completion is fail-open.
                logger.debug("default inference span completion failed", exc_info=True)

    return _cm()


def default_on_event(name: str, **fields: Any) -> None:
    """Default ``on_event`` seam: emit an ``agentic_harness.shared.observability`` event."""
    inst = _instrumentation()
    if inst is None:
        return
    try:
        inst.event(name, attributes=fields)
    except Exception:  # noqa: BLE001
        logger.debug("default inference event failed", exc_info=True)


def default_on_token_metric(result: dict, *, model: str, route: str) -> None:
    """Default ``on_token_metric`` seam: record total LLM tokens as a counter.

    Uses the engine's :func:`agentic_harness.execution.inference.converse.token_usage_of` to read
    the usage block; records the total token count dimensioned by model + route.
    Best-effort; never raises.
    """
    inst = _instrumentation()
    if inst is None:
        return
    definitions = _token_metric_definitions()
    if not definitions:
        return
    try:
        from agentic_harness.execution.inference.converse import (
            cache_token_usage_of,
            token_usage_of,
        )

        _in, _out, total = token_usage_of(result)
        cache_read, cache_write = cache_token_usage_of(result)
        attributes = {"model": model, "route": route}
        inst.counter(definitions[0], total, attributes=attributes)
        if cache_read:
            inst.counter(definitions[1], cache_read, attributes=attributes)
        if cache_write:
            inst.counter(definitions[2], cache_write, attributes=attributes)
    except Exception:  # noqa: BLE001
        logger.debug("default inference token metric failed", exc_info=True)
