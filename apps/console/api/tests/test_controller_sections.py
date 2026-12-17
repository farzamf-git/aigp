"""CON-4: the Controller screens' Enforce call (create a draft, then activate it on the head it was edited on)."""

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from agentic_harness.core import ControlProfileManifest
from aigp_console_api import control_bundles
from aigp_console_api.control_bundles import ControlBundlePublisher
from aigp_console_api.main import create_app
from aigp_console_api.state import ConsoleState

HUB = "organisation:hub"


class Signer:
    algorithm = "ECDSA_SHA_256"
    key_id = "arn:aws:kms:us-west-2:111122223333:key/11111111-1111-1111-1111-111111111111"
    private = ec.generate_private_key(ec.SECP256R1())

    def sign(self, payload):
        return self.private.sign(payload, ec.ECDSA(hashes.SHA256()))


class CreateOnlyS3(dict):
    def put_create_only(self, key, content):
        self.setdefault(key, content)
        return f"v-{len(self)}"

    def read(self, key):
        return self[key]


def manifest(version):
    return ControlProfileManifest(
        profile_id="control:hub", version=version, scope_ref=HUB, identity_profile_ref="identity:strict@1",
        policy_profile_refs=("policy:baseline@1",), contract_profile_refs=("contracts:strict@1",),
        observability_profile_ref="observability:e2e@1", health_profile_ref="health:production@1",
        ci_profile_ref="ci:release@1", cd_profile_ref="cd:production@1", mode="enforce",
    )


CONTROLLER = {"X-AIGP-Subject": "controller:test", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*"}
BUILDER = {"X-AIGP-Subject": "builder:test", "X-AIGP-Scopes": "*",
           "X-AIGP-Actions": "control:read,control:draft,control:simulate,build:read"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    publisher = ControlBundlePublisher(store=CreateOnlyS3(), signer=Signer(), environment="environment:np")
    monkeypatch.setattr(control_bundles, "publisher_from_environment", lambda environ=None, record_keys=frozenset: publisher)
    return TestClient(create_app(ConsoleState()))


def draft(client, version):
    response = client.post("/v1/control/drafts", json=manifest(version).model_dump(mode="json"), headers=CONTROLLER)
    assert response.status_code == 201, response.text
    return response.json()


def enforce(client, body, expected_head_version, headers=CONTROLLER):
    return client.post(f"/v1/control/drafts/{body['draft_ref']}/activate", headers=headers,
                       json={"expected_digest": body["effective_digest"], "expected_head_version": expected_head_version})


def head_version(client):
    return client.get("/v1/control/bundles/head", params={"scope_ref": HUB}, headers=CONTROLLER).json()["version"]


def test_enforce_from_a_non_controller_is_refused_with_403(client):
    assert enforce(client, draft(client, 1), 0, headers=BUILDER).status_code == 403
    assert client.get("/v1/control/bundles/head", params={"scope_ref": HUB}, headers=CONTROLLER).status_code == 404


def test_enforce_on_a_moved_head_is_refused_with_409_and_writes_nothing(client):
    assert enforce(client, draft(client, 1), 0).status_code == 200
    edited_on = head_version(client)
    late = draft(client, 2)  # the Controller edits on head v1
    assert enforce(client, draft(client, 3), edited_on).status_code == 200  # someone else enforces first
    refused = enforce(client, late, edited_on)
    assert refused.status_code == 409 and "moved" in refused.json()["detail"]
    assert head_version(client) == 2
    active = client.get("/v1/control/activation", params={"scope_ref": HUB}, headers=CONTROLLER).json()
    assert active["profile_ref"] == "control:hub@3"


def test_enforce_without_a_head_version_keeps_the_old_behaviour(client):
    assert enforce(client, draft(client, 1), None).status_code == 200
    assert enforce(client, draft(client, 2), 5).status_code == 409
