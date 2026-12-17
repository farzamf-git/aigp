"""Deterministic PII detection, redaction, and enforcement.

One source of truth for the PII shapes a platform detects. Each :class:`Detector`
is a named, compiled regex with a typed placeholder, so redaction is typed
(``[redacted-email]``) rather than a blanket mask, and a scan reports WHICH
detector matched WHERE.

Detectors are individually selectable (``detectors=`` arg) so a call site can
adopt this module while pinning exactly the shapes it wants. This is the
always-on, dependency-light guardrail plane: only ``re``/``dataclasses``, no AWS
or model deps.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


class GuardrailViolation(Exception):
    """Raised by :func:`enforce` when a value carries disallowed PII.

    Carries the offending :class:`Finding` list so a caller can log which
    detectors tripped and where, then map it to a rejected request / HITL route.
    """

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        detail = ", ".join(sorted({f.detector for f in findings}))
        super().__init__(f"guardrail violation: disallowed PII detected ({detail})")


@dataclass(frozen=True)
class Detector:
    """A named PII detector: a compiled regex + the placeholder it redacts to."""

    name: str
    pattern: re.Pattern[str]
    placeholder: str


@dataclass(frozen=True)
class Finding:
    """A single PII match: which detector, the matched text, and where.

    ``location`` is a dotted path into the scanned structure (e.g.
    ``financial.income`` or ``policy_results[0].explanation``) or ``""`` for a
    bare string scan.
    """

    detector: str
    match: str
    location: str


# ── Detector registry (one definition per shape) ─────────────────────────────
#
# NOTE: order matters for redaction — more specific detectors (SSN, credit card)
# run before broad digit-run detectors so a SSN isn't first mangled by a generic
# long-number mask. ``redact`` applies detectors in the given sequence order.

# Email — the broad shape (\w includes digits/underscore).
EMAIL = Detector("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[redacted-email]")

# US SSN: 3-2-4 grouped digits.
US_SSN = Detector("us_ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[redacted-ssn]")

# Credit/debit card: 13-16 digit runs, optionally grouped by spaces/hyphens.
CREDIT_CARD = Detector(
    "credit_card",
    re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "[redacted-card]",
)

# US phone: (123) 456-7890 / 123-456-7890 / 123.456.7890 / +1 variants.
PHONE = Detector(
    "phone",
    re.compile(r"\b(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b"),
    "[redacted-phone]",
)

# US bank account: 8-17 digit runs (kept conservative to avoid over-matching).
US_BANK_ACCOUNT = Detector("us_bank_account", re.compile(r"\b\d{8,17}\b"), "[redacted-account]")

# Currency amount.
CURRENCY = Detector("currency", re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?"), "[redacted-amount]")

# Long digit runs. Two granularities are provided as distinct detectors so a
# call site can keep an exact historical behavior:
#   - LONG_NUMBER_4: ``\b\d{4,}\b`` -> ``[redacted]``
#   - LONG_DIGITS_7: ``\d{7,}`` -> ``[redacted-number]``
LONG_NUMBER_4 = Detector("long_number", re.compile(r"\b\d{4,}\b"), "[redacted]")
LONG_DIGITS_7 = Detector("long_digits", re.compile(r"\d{7,}"), "[redacted-number]")


DETECTORS: dict[str, Detector] = {
    d.name: d
    for d in (
        EMAIL,
        US_SSN,
        CREDIT_CARD,
        PHONE,
        US_BANK_ACCOUNT,
        CURRENCY,
        LONG_NUMBER_4,
        LONG_DIGITS_7,
    )
}

# The broad default set used when a caller doesn't pin detectors: the richer,
# domain-aware detectors (specific-before-generic order) that enforcement
# boundaries (egress, output scans) want.
DEFAULT_DETECTORS: tuple[Detector, ...] = (
    EMAIL,
    US_SSN,
    CREDIT_CARD,
    PHONE,
    CURRENCY,
    LONG_NUMBER_4,
)


def _resolve(detectors: Iterable[Detector | str] | None) -> tuple[Detector, ...]:
    """Resolve a detector selection (Detector objects or names) to Detectors."""
    if detectors is None:
        return DEFAULT_DETECTORS
    resolved: list[Detector] = []
    for d in detectors:
        if isinstance(d, Detector):
            resolved.append(d)
        else:
            try:
                resolved.append(DETECTORS[d])
            except KeyError as e:
                raise KeyError(f"unknown detector {d!r}") from e
    return tuple(resolved)


def redact(text: str | None, *, detectors: Iterable[Detector | str] | None = None) -> str | None:
    """Mask detected PII in ``text``, applying detectors in order.

    Returns the input unchanged when it is falsy or not a string-bearing value.
    Idempotent for the default detectors: re-running over already-redacted text
    is a no-op because the placeholders contain no matchable PII shapes.
    """
    if not text:
        return text
    result = text
    for det in _resolve(detectors):
        result = det.pattern.sub(det.placeholder, result)
    return result


def scan(
    value: Any,
    *,
    detectors: Iterable[Detector | str] | None = None,
    _location: str = "",
) -> list[Finding]:
    """Recursively scan ``value`` for PII; return typed :class:`Finding` objects.

    Traverses str/dict/list/tuple/set. Each match records the detector name, the
    matched substring, and a dotted ``location`` path into the structure. Empty
    list means clean.
    """
    dets = _resolve(detectors)
    findings: list[Finding] = []

    if isinstance(value, str):
        for det in dets:
            for m in det.pattern.finditer(value):
                findings.append(Finding(det.name, m.group(0), _location))
        return findings

    if isinstance(value, dict):
        for k, v in value.items():
            child = f"{_location}.{k}" if _location else str(k)
            findings.extend(scan(v, detectors=dets, _location=child))
        return findings

    if isinstance(value, (list, tuple, set)):
        for i, v in enumerate(value):
            child = f"{_location}[{i}]"
            findings.extend(scan(v, detectors=dets, _location=child))
        return findings

    return findings


def contains_pii(value: Any, *, detectors: Iterable[Detector | str] | None = None) -> bool:
    """Boolean convenience over :func:`scan` — True if any detector matches."""
    return bool(scan(value, detectors=detectors))


def enforce(value: Any, *, detectors: Iterable[Detector | str] | None = None) -> None:
    """Fail-closed gate: raise :class:`GuardrailViolation` if ``value`` has PII.

    For boundaries that must never leak (an egress hop, tool responses that
    re-enter a prompt). No-op when clean.
    """
    findings = scan(value, detectors=detectors)
    if findings:
        raise GuardrailViolation(findings)
