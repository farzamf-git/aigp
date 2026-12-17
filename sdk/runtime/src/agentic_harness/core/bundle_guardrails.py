"""Hub and spoke Bedrock Guardrails resolved for a model route (CTL-9, rules v12 and v21).

Rules only. Control defines Guardrails at the hub; a spoke may only add: its
own Guardrails, or turning them on. It never removes a hub Guardrail, replaces
its version or turns them off while the hub has them on. ``enabled=None``
takes the profile's ``guardrails_default`` (``production/hardening.toml``: off
in demo, on in prod). Execution (EXE-2) calls ``ApplyGuardrail`` with every
resolved numbered version on each model route; a route whose Guardrails are on
but none is defined is refused there (fail closed).
"""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.core.control_bundle import GuardrailRef
from agentic_harness.shared.contracts import ImmutableSchema

MAX_ROUTE_GUARDRAILS = 2  # each one is an ApplyGuardrail call per direction on every model call
GUARDRAILS_DEFAULTS = {"on": True, "off": False}


class GuardrailSettings(ImmutableSchema):
    """The Guardrails of one scope: definitions at the hub, additions at a spoke."""

    guardrails: tuple[GuardrailRef, ...] = Field(default=(), max_length=MAX_ROUTE_GUARDRAILS)
    enabled: bool | None = None  # None takes guardrails_default (hub) or the hub's value (spoke)

    @model_validator(mode="after")
    def _distinct(self) -> GuardrailSettings:
        names = [item.guardrail_identifier for item in self.guardrails]
        if len(set(names)) != len(names):
            raise ValueError("A scope names each Guardrail once, at one numbered version")
        return self


def guardrails_default_on(value: str) -> bool:
    if value not in GUARDRAILS_DEFAULTS:
        raise ValueError("guardrails_default must be 'on' or 'off'")
    return GUARDRAILS_DEFAULTS[value]


def resolve_guardrails(
    hub: GuardrailSettings, spoke: GuardrailSettings | None = None, *, default: str
) -> tuple[GuardrailRef, ...] | None:
    """Return the Guardrails a model route applies, hub first; ``None`` when they are off."""
    hub_on = guardrails_default_on(default) if hub.enabled is None else hub.enabled
    if spoke is None:
        on, refs = hub_on, hub.guardrails
    else:
        if hub_on and spoke.enabled is False:
            raise ValueError("A spoke cannot turn off the hub's Guardrails; it may only add")
        hub_names = {item.guardrail_identifier for item in hub.guardrails}
        if replaced := sorted(hub_names & {item.guardrail_identifier for item in spoke.guardrails}):
            raise ValueError(f"A spoke only adds Guardrails; it cannot restate or re-version hub {replaced}")
        on, refs = hub_on if spoke.enabled is None else spoke.enabled, (*hub.guardrails, *spoke.guardrails)
    if len(refs) > MAX_ROUTE_GUARDRAILS:
        raise ValueError(f"A model route applies at most {MAX_ROUTE_GUARDRAILS} Guardrails (hub and spoke)")
    return refs if on else None


__all__ = [
    "GUARDRAILS_DEFAULTS",
    "MAX_ROUTE_GUARDRAILS",
    "GuardrailSettings",
    "guardrails_default_on",
    "resolve_guardrails",
]
