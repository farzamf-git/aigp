"""CTL-9: hub and spoke Guardrails, spokes only add, on by default in prod (gap 47, v12, v21)."""

import pytest
from pydantic import ValidationError

from agentic_harness.core.bundle_guardrails import GuardrailSettings, resolve_guardrails
from agentic_harness.core.control_bundle import ControlBundle, GuardrailRef

HUB = GuardrailRef(guardrail_identifier="gr-hub", version="3")
SPOKE = GuardrailRef(guardrail_identifier="gr-spoke", version="1")


def test_default_decides_until_control_turns_guardrails_on_or_off():
    hub = GuardrailSettings(guardrails=(HUB,))
    assert resolve_guardrails(hub, default="off") is None  # demo
    assert resolve_guardrails(hub, default="on") == (HUB,)  # prod
    assert resolve_guardrails(hub.model_copy(update={"enabled": True}), default="off") == (HUB,)
    assert resolve_guardrails(GuardrailSettings(), default="on") == ()  # on with none defined: routes refuse
    with pytest.raises(ValueError, match="on' or 'off"):
        resolve_guardrails(hub, default="audit")


def test_a_spoke_only_adds():
    hub = GuardrailSettings(guardrails=(HUB,))
    assert resolve_guardrails(hub, GuardrailSettings(guardrails=(SPOKE,)), default="on") == (HUB, SPOKE)
    # In demo a spoke may turn Guardrails on for itself, with the hub's first.
    assert resolve_guardrails(hub, GuardrailSettings(enabled=True), default="off") == (HUB,)
    with pytest.raises(ValueError, match="cannot turn off"):
        resolve_guardrails(hub, GuardrailSettings(enabled=False), default="on")
    with pytest.raises(ValueError, match="restate or re-version"):  # removing a hub filter by re-versioning it
        resolve_guardrails(hub, GuardrailSettings(guardrails=(HUB.model_copy(update={"version": "1"}),)),
                           default="on")
    two = GuardrailSettings(guardrails=(SPOKE, GuardrailRef(guardrail_identifier="gr-other", version="2")))
    with pytest.raises(ValueError, match="at most 2"):
        resolve_guardrails(hub, two, default="on")


def test_draft_and_duplicate_guardrails_are_refused_in_the_bundle():
    with pytest.raises(ValidationError):
        GuardrailRef(guardrail_identifier="gr-hub", version="DRAFT")
    with pytest.raises(ValidationError, match="once"):
        GuardrailSettings(guardrails=(HUB, HUB))
    assert ControlBundle(bundle_id="hub", version=1, scope_ref="organisation:hub", guardrails=(HUB,)).guardrails == (HUB,)
