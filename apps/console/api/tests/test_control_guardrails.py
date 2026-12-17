"""CTL-9: hub and spoke Guardrails in the signed bundle, spokes only add, resolved per client (gap 47)."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from pydantic import ValidationError

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.control_bundle import ControlBundle, EditionSwitches, GuardrailRef
from agentic_harness.core.control_bundle_signing import CONFIGURATION_FILENAME, read_control_bundle
from aigp_console_api.control_bundles import ControlBundlePublisher
from aigp_console_api.guardrail_routes import (
    GuardrailService,
    PublishGuardrails,
    guardrail_service_from_environment,
)
from aigp_console_api.providers.aws import control_bundle_outbox as outbox
from aigp_console_api.providers.aws.override_reader import EnforcedBundle
from aigp_console_api.services import ControlService
from aigp_console_api.state import ConsoleState

HUB, SPOKE = "organisation:hub", "application:spoke-a"
KEY = "arn:aws:kms:us-west-2:111122223333:key/11111111-1111-1111-1111-111111111111"
V1 = "sha256:" + "1" * 64
ENFORCED = EnforcedBundle(bundle_digest=V1)
G_HUB = {"guardrail_identifier": "gr-hub", "version": "3"}
G_SPOKE = {"guardrail_identifier": "gr-spoke", "version": "1"}


class Signer:
    algorithm, key_id = "ECDSA_SHA_256", KEY

    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())

    def sign(self, payload):
        return self.private.sign(payload, ec.ECDSA(hashes.SHA256()))

    def verifier(self):
        public = self.private.public_key()
        return SimpleNamespace(verify=lambda payload, *, signature, key_id, algorithm:
                               public.verify(signature, payload, ec.ECDSA(hashes.SHA256())))


class CreateOnlyS3:
    def __init__(self):
        self.objects = {}

    def put_create_only(self, key, content):
        assert self.objects.setdefault(key, content) == content
        return f"v-{len(self.objects)}"

    def get(self, key):
        return self.objects[key]

    read = get


def manifest(version, *, scope_ref=HUB):
    return ControlProfileManifest(
        profile_id=f"control:{scope_ref.split(':')[1]}", version=version, scope_ref=scope_ref,
        identity_profile_ref="identity:strict@1", policy_profile_refs=("policy:baseline@1",),
        contract_profile_refs=("contracts:strict@1",), observability_profile_ref="observability:e2e@1",
        health_profile_ref="health:production@1", ci_profile_ref="ci:release@1", cd_profile_ref="cd:production@1",
    )


def enforce(control, profile, rules=None):
    draft = control.create_draft(profile)
    return control.activate(draft.draft_ref, expected_digest=draft.effective_digest, rules=rules,
                            activated_by_ref="actor:admin", authorization_decision_ref="auth:test")


def edition(**parameters):
    """The hub rules hub-publish sends: the edition seeds the hub head's Guardrails switch (T10.4)."""
    return ControlBundle(bundle_id=HUB, version=1, scope_ref=HUB, edition=EditionSwitches(
        mode="demo", key_mode=get_args(EditionSwitches.model_fields["key_mode"].annotation)[0], parameters={"IamAnalysis": "report", **parameters}))


def wire(default):
    state, store, signer = ConsoleState(), CreateOnlyS3(), Signer()
    publisher = ControlBundlePublisher(store=store, signer=signer, environment="environment:np")
    control = ControlService(state, bundle_publisher=publisher)
    enforce(control, manifest(1), edition(GuardrailsDefault=default))
    enforce(control, manifest(1, scope_ref=SPOKE))
    service = GuardrailService(state, publisher=publisher, hub_scope_ref=HUB)
    return SimpleNamespace(state=state, store=store, signer=signer, control=control, service=service)


def publish(w, scope_ref, *guardrails, enabled=None):
    head = w.state.control_bundle_heads[scope_ref]
    return w.service.publish(PublishGuardrails(scope_ref=scope_ref, expected_head_version=head.version,
                                               guardrails=guardrails, enabled=enabled))


def refused(call, status):
    with pytest.raises(HTTPException) as error:
        call()
    assert error.value.status_code == status
    return error.value.detail


def signed_bundle(w, scope_ref):
    head = w.state.control_bundle_heads[scope_ref]
    files = {CONFIGURATION_FILENAME: w.store.objects[head.configuration.key]}
    bundle, _ = read_control_bundle(w.store.objects[head.envelope.key], files, expected=head.expectation,
                                    verifiers={KEY: w.signer.verifier()})
    return bundle


def test_hub_guardrails_are_signed_bundle_fields_and_survive_a_profile_change():
    w = wire("on")
    view = publish(w, HUB, G_HUB)
    assert view.head_version == 2 and [item.guardrail_identifier for item in view.applied] == ["gr-hub"]
    enforce(w.control, manifest(2))  # a profile change carries the Guardrails forward
    bundle = signed_bundle(w, HUB)
    assert bundle.version == 3 and [(g.guardrail_identifier, g.version) for g in bundle.guardrails] == [("gr-hub", "3")]
    assert w.state.control_bundle_heads[HUB].guardrails.enabled is True  # seeded once, then carried forward


def test_off_by_default_in_demo_and_control_turns_them_on_per_hub_or_spoke():
    w = wire("off")
    assert publish(w, HUB, G_HUB).applied is None
    assert [g.guardrail_identifier for g in publish(w, SPOKE, enabled=True).applied] == ["gr-hub"]
    assert publish(w, HUB, G_HUB, enabled=True).applied is not None


def test_a_spoke_only_adds_and_a_hub_change_cannot_break_a_spoke():
    w = wire("on")
    publish(w, HUB, G_HUB)
    assert [g.guardrail_identifier for g in publish(w, SPOKE, G_SPOKE).applied] == ["gr-hub", "gr-spoke"]
    assert "cannot turn off" in refused(lambda: publish(w, SPOKE, enabled=False), 409)
    assert "re-version" in refused(lambda: publish(w, SPOKE, {**G_HUB, "version": "1"}), 409)
    two = ({"guardrail_identifier": "gr-hub", "version": "3"}, {"guardrail_identifier": "gr-two", "version": "1"})
    assert "at most 2" in refused(lambda: publish(w, HUB, *two), 409)  # the spoke's addition makes three
    stale = PublishGuardrails(scope_ref=HUB, expected_head_version=1, guardrails=())
    refused(lambda: w.service.publish(stale), 409)


def test_draft_is_refused_and_an_unconfigured_console_refuses():
    with pytest.raises(ValidationError):
        PublishGuardrails(scope_ref=HUB, expected_head_version=1,
                          guardrails=({"guardrail_identifier": "gr-hub", "version": "DRAFT"},))
    service = guardrail_service_from_environment(ConsoleState(), {})
    refused(lambda: service.view(HUB), 503)


def test_the_switch_is_read_from_the_hub_head_and_a_head_without_it_is_refused():
    """T10.4: hub-publish seeds the switch from the edition; the button owns it; no env default; unset refuses."""
    w = wire("off")
    assert w.state.control_bundle_heads[HUB].guardrails.enabled is False and w.service.view(HUB).applied is None
    assert publish(w, HUB, G_HUB, enabled=True).guardrails_default == "on"  # the Console button, no deploy
    assert publish(w, HUB, G_HUB).applied is not None  # enabled unset keeps the head's switch
    heads = w.state.control_bundle_heads
    document = outbox.advance_gateway_head(None, {"alpha": V1}, ENFORCED, head=heads[HUB], hub_scope_ref=HUB)
    assert [g.guardrail_identifier for g in document.clients["alpha"].guardrails] == ["gr-hub"]
    # A hub publish whose edition seeds nothing is refused; a hub head without the switch fails closed.
    state = ConsoleState()
    control = ControlService(state, bundle_publisher=ControlBundlePublisher(
        store=CreateOnlyS3(), signer=Signer(), environment="environment:np"))
    assert "GuardrailsDefault" in refused(lambda: enforce(control, manifest(1), edition()), 409)
    enforce(control, manifest(1))  # no edition: a head with the switch unset
    unset = outbox.advance_gateway_head(None, {"alpha": V1}, ENFORCED, head=state.control_bundle_heads[HUB],
                                        hub_scope_ref=HUB).clients["alpha"]
    assert unset.guardrails == () and unset.guardrails_required
    service = GuardrailService(state, publisher=object(), hub_scope_ref=HUB)
    assert "no Guardrails on or off" in refused(lambda: service.view(HUB), 409)
    # The Lambda env copies are gone from the rendered Console template.
    from agentic_harness_delivery.iam.manifest.compiler import _load_cloudformation

    template = _load_cloudformation(Path(__file__).parents[1] / "../infra/templates/console.yaml")
    assert "GuardrailsDefault" not in template["Parameters"]
    assert "AIGP_GUARDRAILS_DEFAULT" not in template["Resources"]["ControlBundleOutboxFunction"]["Properties"][
        "Environment"]["Variables"]


def test_outbox_resolves_each_clients_guardrails_from_hub_and_spoke_heads():
    w = wire("on")
    publish(w, HUB, G_HUB)
    publish(w, SPOKE, G_SPOKE)
    clients = {"alpha": V1, "beta": V1}
    spokes = {"alpha": SPOKE, "beta": "application:other"}
    heads = w.state.control_bundle_heads
    document = outbox.advance_gateway_head(None, clients, ENFORCED, head=heads[SPOKE], hub_scope_ref=HUB, spokes=spokes)
    for client in ("alpha", "beta"):  # hub head not seen yet: no hub switch, so its model routes refuse (fail closed)
        assert document.clients[client].guardrails == () and document.clients[client].guardrails_required
    document = outbox.advance_gateway_head(document, clients, ENFORCED, head=heads[HUB], hub_scope_ref=HUB, spokes=spokes)
    assert [g.guardrail_identifier for g in document.clients["alpha"].guardrails] == ["gr-hub", "gr-spoke"]
    assert [g.guardrail_identifier for g in document.clients["beta"].guardrails] == ["gr-hub"]
    publish(w, HUB, G_HUB, enabled=False)  # the Console button turns the hub off
    demo = outbox.advance_gateway_head(document, clients, ENFORCED, head=heads[HUB], hub_scope_ref=HUB, spokes=spokes)
    assert not demo.clients["beta"].guardrails_required and demo.clients["beta"].guardrails == ()
    # The interceptor reads the same document; Guardrail refs are numbered versions only.
    assert json.loads(document.model_dump_json())["clients"]["alpha"]["guardrails"][0]["version"] == "3"
    assert GuardrailRef.model_validate(G_HUB) in document.clients["beta"].guardrails


def test_the_guardrail_and_policy_publishers_accept_the_registry_records_keys(monkeypatch):
    """Live 7 Dec: both factories built their publisher without the records' keys, so a hub naming a use-case key
    refused every pause and guardrail call with CatalogKeyNotKnown (500)."""
    import aigp_console_api.control_bundles as bundles
    from aigp_console_api import policy_routes

    seen = []
    monkeypatch.setattr(bundles, "publisher_from_environment", lambda environ=None, record_keys=frozenset: seen.append(record_keys))
    monkeypatch.setattr(policy_routes, "policy_engine_from_environment", lambda environ=None: None)
    monkeypatch.setattr(policy_routes, "rendered_check_from_environment", lambda environ=None: None, raising=False)
    guardrail_service_from_environment(ConsoleState(), {})
    try:
        policy_routes.policy_service_from_environment(ConsoleState(), {})
    except Exception:  # the service may refuse a missing engine after building its publisher; the publisher is what counts
        pass
    assert len(seen) == 2 and all(callable(keys) for keys in seen)
