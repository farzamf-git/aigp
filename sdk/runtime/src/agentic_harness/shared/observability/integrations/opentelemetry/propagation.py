"""Trusted OpenTelemetry trace and baggage propagation across boundaries."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from enum import StrEnum
from urllib.parse import quote, unquote

from opentelemetry import baggage, context, propagate
from opentelemetry.context import Context
from pydantic import Field, field_validator

from agentic_harness.shared.contracts import ImmutableSchema

_BAGGAGE_KEY = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
_TRACEPARENT = re.compile(r"^00-(?!0{32})[0-9a-f]{32}-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}$")
_W3C_BAGGAGE_KEY = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_W3C_BAGGAGE_KEY_SAFE = "!#$%&'*+-.^_`|~"
_MAX_BAGGAGE_BYTES = 8192
_DEFAULT_BAGGAGE_KEYS = frozenset(
    {
        "agentic.continuation_ref",
        "agentic.correlation_id",
        "agentic.journey_id",
        "agentic.run_id",
        "session.id",
    }
)
_DENIED_KEY_FRAGMENTS = (
    "authorization",
    "claim",
    "cookie",
    "credential",
    "identity",
    "password",
    "principal",
    "secret",
    "tenant",
    "token",
)


class PropagationBoundary(StrEnum):
    """Trust classification for an inbound propagation boundary."""

    EXTERNAL = "external"
    TRUSTED_INTERNAL = "trusted_internal"


class TrustedBaggagePolicy(ImmutableSchema):
    """Allowlist and bounds applied before baggage crosses a boundary.

    The default intentionally excludes identity, authorization, claims, raw
    tenant identifiers, and credentials. Consumers may narrow the allowlist.
    Adding a denied identity/security key requires changing this reusable
    policy rather than accidentally trusting caller metadata.
    """

    allowed_keys: frozenset[str] = _DEFAULT_BAGGAGE_KEYS
    max_items: int = Field(default=8, ge=0, le=32)
    max_value_length: int = Field(default=256, ge=1, le=1024)
    accept_external_baggage: bool = False
    propagate_trace_state: bool = True

    @field_validator("allowed_keys")
    @classmethod
    def _validate_allowed_keys(cls, keys: frozenset[str]) -> frozenset[str]:
        normalized = frozenset(key.strip().lower() for key in keys if key.strip())
        for key in normalized:
            if _BAGGAGE_KEY.fullmatch(key) is None:
                raise ValueError(f"invalid baggage key {key!r}")
            if any(fragment in key for fragment in _DENIED_KEY_FRAGMENTS):
                raise ValueError(f"identity/security baggage key {key!r} is not allowed")
        return normalized


class SanitizedPropagation(ImmutableSchema):
    """Inspectable result of sanitizing one inbound carrier."""

    carrier: dict[str, str] = Field(default_factory=dict)
    accepted_baggage: dict[str, str] = Field(default_factory=dict)
    dropped_baggage_keys: tuple[str, ...] = ()
    boundary: PropagationBoundary


def normalize_headers(headers: Mapping[str, object] | None) -> dict[str, str]:
    """Return a lowercase, string-only copy of a propagation carrier."""

    normalized: dict[str, str] = {}
    for key, value in (headers or {}).items():
        name = str(key).strip().lower()
        if name:
            normalized[name] = str(value).strip()
    return normalized


def parse_baggage(value: str | None) -> dict[str, str]:
    """Parse bounded W3C baggage, omitting optional member properties."""

    if not value:
        return {}
    if len(value) > _MAX_BAGGAGE_BYTES:
        raise ValueError("baggage exceeds the 8192-byte propagation limit")
    result: dict[str, str] = {}
    for raw_member in value.split(","):
        member = raw_member.strip()
        if not member:
            continue
        pair = member.split(";", 1)[0]
        if "=" not in pair:
            raise ValueError("malformed W3C baggage member")
        raw_key, raw_value = pair.split("=", 1)
        key = unquote(raw_key.strip())
        if _W3C_BAGGAGE_KEY.fullmatch(key) is None:
            raise ValueError("invalid W3C baggage key")
        result[key] = unquote(raw_value.strip())
    return result


def format_baggage(values: Mapping[str, str]) -> str | None:
    """Encode a mapping as deterministic bounded W3C baggage."""

    members: list[str] = []
    for key in sorted(values):
        if _W3C_BAGGAGE_KEY.fullmatch(key) is None:
            raise ValueError("invalid W3C baggage key")
        encoded_key = quote(key, safe=_W3C_BAGGAGE_KEY_SAFE)
        encoded_value = quote(str(values[key]), safe="")
        members.append(f"{encoded_key}={encoded_value}")
    encoded = ",".join(members)
    if len(encoded) > _MAX_BAGGAGE_BYTES:
        raise ValueError("baggage exceeds the 8192-byte propagation limit")
    return encoded or None


def _normalized_carrier(headers: Mapping[str, str]) -> dict[str, str]:
    return normalize_headers(headers)


def _safe_baggage(
    values: Mapping[str, object],
    policy: TrustedBaggagePolicy,
) -> tuple[dict[str, str], tuple[str, ...]]:
    accepted: dict[str, str] = {}
    dropped: set[str] = set()
    for raw_key in sorted(values, key=str):
        key = str(raw_key).strip().lower()
        raw_value = values[raw_key]
        if (
            len(accepted) >= policy.max_items
            or key not in policy.allowed_keys
            or _BAGGAGE_KEY.fullmatch(key) is None
            or not isinstance(raw_value, str)
        ):
            dropped.add(key or "<empty>")
            continue
        value = raw_value.strip()
        if (
            not value
            or len(value) > policy.max_value_length
            or _CONTROL_CHARACTER.search(value) is not None
        ):
            dropped.add(key)
            continue
        accepted[key] = value
    return accepted, tuple(sorted(dropped))


def valid_traceparent(value: object) -> str | None:
    """Return a strict W3C version-00 ``traceparent`` or ``None``; never raises.

    An invalid value is dropped, not denied: a bad trace header must not refuse a call.
    """

    return value if isinstance(value, str) and _TRACEPARENT.fullmatch(value) else None


def sanitize_inbound_headers(
    headers: Mapping[str, str],
    *,
    boundary: PropagationBoundary = PropagationBoundary.EXTERNAL,
    policy: TrustedBaggagePolicy | None = None,
) -> SanitizedPropagation:
    """Return only validated W3C trace headers and trusted baggage.

    ``X-Amzn-Trace-Id`` and every application/identity header are deliberately
    omitted. W3C syntax validation remains the configured OpenTelemetry
    propagator's responsibility during extraction.
    """

    resolved = policy or TrustedBaggagePolicy()
    incoming = _normalized_carrier(headers)
    carrier: dict[str, str] = {}
    if traceparent := valid_traceparent(incoming.get("traceparent")):
        carrier["traceparent"] = traceparent
    if resolved.propagate_trace_state and (tracestate := incoming.get("tracestate")):
        if len(tracestate) <= 512 and _CONTROL_CHARACTER.search(tracestate) is None:
            carrier["tracestate"] = tracestate

    raw_baggage: dict[str, object] = {}
    if incoming.get("baggage"):
        baggage_context = propagate.extract({"baggage": incoming.get("baggage", "")})
        raw_baggage = dict(baggage.get_all(context=baggage_context))
    if boundary is PropagationBoundary.TRUSTED_INTERNAL or resolved.accept_external_baggage:
        accepted, dropped = _safe_baggage(raw_baggage, resolved)
    else:
        accepted = {}
        dropped = tuple(sorted(str(key).strip().lower() for key in raw_baggage))
    if accepted:
        baggage_context = Context()
        for key, value in accepted.items():
            baggage_context = baggage.set_baggage(key, value, context=baggage_context)
        baggage_carrier: dict[str, str] = {}
        propagate.inject(baggage_carrier, context=baggage_context)
        if value := baggage_carrier.get("baggage"):
            carrier["baggage"] = value
    return SanitizedPropagation(
        carrier=carrier,
        accepted_baggage=accepted,
        dropped_baggage_keys=dropped,
        boundary=boundary,
    )


def extract_trusted_context(
    headers: Mapping[str, str],
    *,
    boundary: PropagationBoundary = PropagationBoundary.EXTERNAL,
    policy: TrustedBaggagePolicy | None = None,
) -> Context:
    """Extract a context only from the sanitized propagation carrier."""

    sanitized = sanitize_inbound_headers(headers, boundary=boundary, policy=policy)
    return propagate.extract(sanitized.carrier)


def inject_trusted_context_headers(
    headers: Mapping[str, str] | None = None,
    *,
    policy: TrustedBaggagePolicy | None = None,
    propagation_context: Context | None = None,
) -> dict[str, str]:
    """Inject trace context plus allowlisted baggage into an outbound carrier."""

    resolved = policy or TrustedBaggagePolicy()
    source_context = propagation_context or context.get_current()
    accepted, _ = _safe_baggage(baggage.get_all(context=source_context), resolved)

    clean_context = Context()
    for key, value in accepted.items():
        clean_context = baggage.set_baggage(key, value, context=clean_context)

    trace_carrier: dict[str, str] = {}
    propagate.inject(trace_carrier, context=source_context)
    clean_carrier: dict[str, str] = {}
    propagate.inject(clean_carrier, context=clean_context)

    result = {str(key): str(value) for key, value in (headers or {}).items()}
    for key in ("traceparent",):
        if value := trace_carrier.get(key):
            result[key] = value
    if resolved.propagate_trace_state and (value := trace_carrier.get("tracestate")):
        result["tracestate"] = value
    else:
        result.pop("tracestate", None)
    if value := clean_carrier.get("baggage"):
        result["baggage"] = value
    else:
        result.pop("baggage", None)
    result.pop("x-amzn-trace-id", None)
    result.pop("X-Amzn-Trace-Id", None)
    return result


@contextmanager
def trusted_inbound_context(
    headers: Mapping[str, str],
    *,
    boundary: PropagationBoundary = PropagationBoundary.EXTERNAL,
    policy: TrustedBaggagePolicy | None = None,
) -> Iterator[Context]:
    """Attach a sanitized inbound context and restore the previous context."""

    extracted = extract_trusted_context(headers, boundary=boundary, policy=policy)
    token = context.attach(extracted)
    try:
        yield extracted
    finally:
        context.detach(token)
