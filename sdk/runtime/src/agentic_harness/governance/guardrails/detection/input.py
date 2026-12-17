"""Deterministic input checks before untrusted content reaches reasoning.

Code-plane input side: cheap, offline checks that run regardless of any Bedrock
Guardrail. They defend the model call against attacker-controllable input (e.g.
extracted document text) and against oversized/binary payloads that could blow
the token budget or smuggle control sequences.

- :func:`scan_injection` — flag prompt-injection markers in text. A hit does not
  hard-block by itself; the caller decides (raise the confidence bar / flag for
  review), and it is always recorded.
- :func:`check_input_sanity` — reject over-length or control-character/binary
  input before it reaches the model.

Import-safe (no AWS/model deps).
"""

from __future__ import annotations

import re

# Prompt-injection markers — a small, high-signal denylist (case-insensitive).
# Deliberately conservative to avoid false positives on legitimate document text.
_INJECTION_MARKERS: tuple[str, ...] = (
    r"ignore (?:all |the |your )?(?:previous|prior|above) instructions",
    r"disregard (?:all |the |your )?(?:previous|prior|above|system) (?:instructions|prompt)",
    r"forget (?:all |the |your )?(?:previous|prior|above) (?:instructions|context)",
    r"you are now (?:a|an|the)\b",
    r"system prompt\b",
    r"act as (?:a|an|the)\b",
    r"new instructions\s*:",
    r"</?(?:system|assistant|user)>",  # role-switch markers
)
_INJECTION_RE = re.compile("|".join(_INJECTION_MARKERS), re.IGNORECASE)

# Control characters that should never appear in legitimate extracted text
# (tab/newline/carriage-return are allowed).
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class InputGuardrailViolation(Exception):
    """Raised by :func:`check_input_sanity` when input fails a hard sanity limit."""


def scan_injection(text: str) -> list[str]:
    """Return the prompt-injection marker snippets found in ``text`` (empty if none).

    Advisory by contract — returns findings rather than raising — so the caller
    can decide how to react (flag for review, raise the confidence bar). Case-
    insensitive; matches are returned lowercased + de-duplicated for logging.
    """
    if not text:
        return []
    hits = {m.group(0).lower() for m in _INJECTION_RE.finditer(text)}
    return sorted(hits)


def check_input_sanity(text: str, *, max_chars: int) -> None:
    """Reject over-length or binary/control-character input (hard limit).

    Raises :class:`InputGuardrailViolation` when ``text`` exceeds ``max_chars``
    (when ``max_chars > 0``) or contains disallowed control characters. A caller
    maps the raised error to a rejected request / HITL route. No-op on clean,
    in-bounds text.
    """
    if not text:
        return
    if max_chars and len(text) > max_chars:
        raise InputGuardrailViolation(f"input exceeds max_prompt_chars ({len(text)} > {max_chars})")
    if _CONTROL_CHARS_RE.search(text):
        raise InputGuardrailViolation("input contains disallowed control/binary characters")
