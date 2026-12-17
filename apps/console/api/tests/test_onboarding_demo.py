import base64
import json
from types import SimpleNamespace

import pytest

from apps.console.api.tests.test_onboarding_contract_config import SCOPE, attested_manifest_fixture
from aigp_console_api.onboarding import demo
from aigp_console_api.onboarding.attestations import dsse_pae, verified_application_manifest
from aigp_console_api.onboarding.canonical import canonical_bytes

KEY = "k" * 32


def signed_inputs(key=KEY):
    manifest_bytes, _, _, _, statement = attested_manifest_fixture()
    payload = json.dumps(statement).encode()
    signature = demo.demo_signature(key.encode(), dsse_pae("application/vnd.in-toto+json", payload))
    envelope = canonical_bytes({"payloadType": "application/vnd.in-toto+json",
                                "payload": base64.urlsafe_b64encode(payload).decode(),
                                "signatures": [{"keyid": "demo", "sig": signature}]})
    artifacts = {"manifest": manifest_bytes, "envelope": envelope}
    repository = SimpleNamespace(get_artifact=lambda scope, ref: artifacts[ref])
    binding = SimpleNamespace(application_ref="application:sample", environment="environment:test",
                              scope_ref=SCOPE, source_policy_ref="policy:source")
    payload_refs = SimpleNamespace(schema_manifest="manifest", source_model_attestation="envelope")
    return manifest_bytes, envelope, repository, binding, payload_refs


def test_demo_key_signed_manifest_passes_every_other_check():
    manifest_bytes, envelope, repository, binding, refs = signed_inputs()
    resolve = demo._demo_resolver(repository, demo.DemoSignatureVerifier(KEY.encode()))
    expectations, verifier = resolve(binding, refs, None)
    manifest = verified_application_manifest(manifest_bytes, envelope, expectations=expectations, verifier=verifier)
    assert manifest.application_ref == "application:sample"


def test_wrong_demo_key_is_rejected():
    manifest_bytes, envelope, repository, binding, refs = signed_inputs(key="x" * 32)
    resolve = demo._demo_resolver(repository, demo.DemoSignatureVerifier(KEY.encode()))
    expectations, verifier = resolve(binding, refs, None)
    with pytest.raises(ValueError, match="No current trusted signer"):
        verified_application_manifest(manifest_bytes, envelope, expectations=expectations, verifier=verifier)


@pytest.mark.parametrize("mode,key", [("production", KEY), ("demo", "short")])
def test_demo_wiring_refuses_production_profile_or_weak_key(monkeypatch, mode, key):
    monkeypatch.setenv("AIGP_HARDENING_MODE", mode)
    monkeypatch.setenv("AIGP_CONSOLE_DEMO_SIGNING_KEY", key)
    with pytest.raises(RuntimeError):
        demo.install(SimpleNamespace(repository=None))
