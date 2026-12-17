"""Minimal console UI primitives for deployment engines.

The engines in this package narrate what they are doing so a caller running a
deploy or teardown sees progress, warnings, and focused failures with a
remediation hint. This is a deliberately small, dependency-free subset — an
application with a richer console can ignore these and read the structured
return values instead.

``StepError`` is the common failure type: it carries an operator-facing hint
alongside the message.
"""

from __future__ import annotations


def hr(char: str = "═") -> str:
    """A horizontal rule the width of a standard step banner."""
    return char * 72


def step(title: str, why: str) -> None:
    """Announce a step: what we're doing and why."""
    print(f"\n{hr()}")
    print(f"▶ {title}")
    print(f"  why: {why}")
    print(hr())


def ok(msg: str) -> None:
    """Report a successful sub-step."""
    print(f"  ✓ {msg}")


def warn(msg: str) -> None:
    """Report a non-fatal warning (skipped/absent resource, best-effort miss)."""
    print(f"  ! {msg}")


def fail(msg: str, hint: str | None = None) -> None:
    """Report a failure line with an optional remediation hint."""
    print(f"  ✗ {msg}")
    if hint:
        print(f"    → {hint}")


def data(label: str, value: object, *, limit: int = 600) -> None:
    """Pretty-print a labelled payload (e.g. stack outputs) as indented JSON."""
    import json

    try:
        rendered = json.dumps(value, indent=2, default=str, sort_keys=True)
    except (TypeError, ValueError):
        rendered = str(value)
    if len(rendered) > limit:
        rendered = rendered[:limit] + f"\n      … (+{len(rendered) - limit} chars truncated)"
    indented = "\n".join(f"      {line}" for line in rendered.splitlines())
    print(f"    {label}:")
    print(indented)


class StepError(Exception):
    """A step failed; carries a remediation hint for the operator."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint
