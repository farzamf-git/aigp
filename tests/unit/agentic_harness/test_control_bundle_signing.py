"""CTL-1 reader: signed control bundles verified through load_compiled_configuration."""

import base64
import json

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from agentic_harness.core.control_bundle import ControlBundle
from agentic_harness.core.control_bundle_signing import (
    CONFIGURATION_FILENAME,
    CONTROL_BUNDLE_PAYLOAD_TYPE,
    compile_control_bundle,
    read_control_bundle,
)
from agentic_harness.core.control_catalog import (
    CatalogLevel,
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    ModelRoute,
)
from agentic_harness.core.control_profiles import ControlMode
from agentic_harness.shared.config.modes import aws_control_posture
from agentic_harness.shared.config.signed import sign_envelope

KEY_A = "arn:aws:kms:us-west-2:111122223333:key/11111111-1111-1111-1111-111111111111"
PROFILE = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/haiku"
SYSTEM = "arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5"
DESTINATION = "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-haiku-5-5"


def route():
    return ModelRoute(model_id="us.anthropic.claude-haiku-5-5", region="us-west-2", inference_profile_arn=PROFILE,
                      source_profile_arn=SYSTEM, destination_model_arns=(DESTINATION,), use_case_ref="probe",
                      lob_ref="lob-a", fallback_profile_arn=None)


def baseline():
    return CiCdBaseline(ci_required_gates=(CiGate.TESTS,), cd_stages=("dev", "test", "prod"),
                        flow_steps=("preflight", "apply"), promotion_approval_required=True,
                        rollback_rule_ref="rollback:v1", retirement_rule_ref="retire:v1")


KEY_B = "arn:aws:kms:us-west-2:111122223333:key/22222222-2222-2222-2222-222222222222"


class LocalSigner:
    """Fake KMS signer: ECDSA P-256 over SHA-256, as KMS ECDSA_SHA_256."""

    algorithm = "ECDSA_SHA_256"

    def __init__(self, key_id):
        self.key_id, self.private = key_id, ec.generate_private_key(ec.SECP256R1())

    def sign(self, payload):
        return self.private.sign(payload, ec.ECDSA(hashes.SHA256()))

    def verifier(self):
        public = self.private.public_key()

        class Verifier:
            def verify(self, payload, *, signature, key_id, algorithm):
                assert algorithm == "ECDSA_SHA_256"
                try:
                    public.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
                except InvalidSignature as error:
                    raise RuntimeError("signature invalid") from error

        return Verifier()


def published(signer, *, payload_type=CONTROL_BUNDLE_PAYLOAD_TYPE):
    bundle = ControlBundle(bundle_id="organisation:hub", version=2, base_version=1,
                           scope_ref="organisation:hub", mode=ControlMode.LOG_ONLY)
    manifest, files, expected = compile_control_bundle(
        bundle, environment="environment:np", source_ref="control:hub@2")
    return bundle, sign_envelope(manifest, payload_type=payload_type, signer=signer), files, expected


def hub_catalog(bundle):
    return ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level=CatalogLevel.HUB,
                          allowed_regions=("us-west-2",), models=(route(),), ci_cd=baseline())


def test_round_trip_returns_the_signed_bundle():
    signer = LocalSigner(KEY_A)
    bundle, envelope, configuration, expected = published(signer)
    assert read_control_bundle(envelope, configuration, expected=expected,
                               verifiers={KEY_A: signer.verifier()}) == (bundle, None)


def test_catalog_is_published_and_read_as_a_pair_with_its_bundle():
    signer = LocalSigner(KEY_A)
    draft = ControlBundle(bundle_id="organisation:hub", version=1, scope_ref="organisation:hub")
    bundle = draft.model_copy(update={"catalog_arns": hub_catalog(draft).named_arns()})
    catalog = hub_catalog(bundle)
    manifest, files, expected = compile_control_bundle(
        bundle, environment="environment:np", source_ref="control:hub@1", catalog=catalog)
    envelope = sign_envelope(manifest, payload_type=CONTROL_BUNDLE_PAYLOAD_TYPE, signer=signer)
    verifiers = {KEY_A: signer.verifier()}
    assert read_control_bundle(envelope, files, expected=expected, verifiers=verifiers) == (bundle, catalog)
    with pytest.raises(ValueError, match="missing or undeclared"):  # the signed manifest pins the catalog
        read_control_bundle(envelope, {CONFIGURATION_FILENAME: files[CONFIGURATION_FILENAME]},
                            expected=expected, verifiers=verifiers)
    with pytest.raises(ValueError, match="another bundle"):
        compile_control_bundle(bundle, environment="environment:np", source_ref="control:hub@1",
                               catalog=hub_catalog(draft))
    with pytest.raises(ValueError, match="outside its bundle"):
        compile_control_bundle(draft, environment="environment:np", source_ref="control:hub@1",
                               catalog=hub_catalog(draft))


def test_reader_refuses_wrong_digest():
    signer = LocalSigner(KEY_A)
    _, envelope, configuration, expected = published(signer)
    other = expected.model_copy(update={"bundle_digest": "sha256:" + "0" * 64})
    with pytest.raises(ValueError, match="approved artifact digest"):
        read_control_bundle(envelope, configuration, expected=other, verifiers={KEY_A: signer.verifier()})
    with pytest.raises(ValueError, match="size or digest"):
        read_control_bundle(envelope, {CONFIGURATION_FILENAME: configuration[CONFIGURATION_FILENAME] + b" "},
                            expected=expected,
                            verifiers={KEY_A: signer.verifier()})


def test_reader_refuses_a_key_outside_the_trusted_set_and_accepts_a_rotated_set():
    old, new = LocalSigner(KEY_A), LocalSigner(KEY_B)
    _, envelope, configuration, expected = published(new)
    with pytest.raises(ValueError, match="outside the trusted set"):
        read_control_bundle(envelope, configuration, expected=expected, verifiers={KEY_A: old.verifier()})
    # Rotation is a new key plus an alias move: the reader trusts both during the move.
    read_control_bundle(envelope, configuration, expected=expected,
                        verifiers={KEY_A: old.verifier(), KEY_B: new.verifier()})


def test_reader_refuses_wrong_payload_type_and_forged_signature():
    signer = LocalSigner(KEY_A)
    _, envelope, configuration, expected = published(signer, payload_type="application/vnd.in-toto+json")
    with pytest.raises(ValueError, match="payload type"):
        read_control_bundle(envelope, configuration, expected=expected, verifiers={KEY_A: signer.verifier()})
    _, envelope, configuration, expected = published(signer)
    forged = json.loads(envelope)
    forged["signatures"][0]["sig"] = base64.b64encode(LocalSigner(KEY_A).sign(b"other")).decode()
    with pytest.raises(RuntimeError, match="signature invalid"):
        read_control_bundle(json.dumps(forged).encode(), configuration, expected=expected,
                            verifiers={KEY_A: signer.verifier()})


@pytest.mark.parametrize(("mode", "engine", "policy"), [
    (ControlMode.ENFORCE, "ENFORCE", "ACTIVE"),
    (ControlMode.LOG_ONLY, "LOG_ONLY", "LOG_ONLY"),
])
def test_mode_mapping_table(mode, engine, policy):
    posture = aws_control_posture(mode)
    assert (posture.engine_mode, posture.policy_state) == (engine, policy)


def test_mode_mapping_refuses_canary_and_unknown_modes():
    for mode in (ControlMode.CANARY, "ENFORCE", ""):
        with pytest.raises(ValueError, match="no AWS policy posture"):
            aws_control_posture(mode)
    assert {str(mode) for mode in ControlMode} - {"canary"} == {"enforce", "log_only"}


def test_gateway_policies_are_signed_as_a_pair_with_their_bundle():
    from agentic_harness.core.control_bundle_signing import POLICIES_FILENAME, read_gateway_policies
    from agentic_harness.core.gateway_policies import GatewayPolicy, GatewayPolicySet

    signer = LocalSigner(KEY_A)
    bundle = ControlBundle(bundle_id="organisation:hub", version=1, scope_ref="organisation:hub")
    rule = GatewayPolicy(name="hub_forbid", language="cedar",
                         statement='forbid (principal, action == AgentCore::Action::"drop", resource);')
    policies = GatewayPolicySet(bundle_ref=bundle.ref, bundle_digest=bundle.digest, policies=(rule,))
    manifest, files, expected = compile_control_bundle(
        bundle, environment="environment:np", source_ref="control:hub@1", policies=policies)
    envelope = sign_envelope(manifest, payload_type=CONTROL_BUNDLE_PAYLOAD_TYPE, signer=signer)
    verifiers = {KEY_A: signer.verifier()}
    assert read_gateway_policies(envelope, files, expected=expected, verifiers=verifiers) == policies
    with pytest.raises(ValueError, match="missing or undeclared"):
        read_gateway_policies(envelope, {CONFIGURATION_FILENAME: files[CONFIGURATION_FILENAME]},
                              expected=expected, verifiers=verifiers)
    other = bundle.model_copy(update={"version": 2})
    with pytest.raises(ValueError, match="another bundle"):
        compile_control_bundle(other, environment="environment:np", source_ref="control:hub@2", policies=policies)
    assert POLICIES_FILENAME in files
    with pytest.raises(ValueError, match="ACTIVE policy names"):
        GatewayPolicy(**{**rule.model_dump(), "enforcement_mode": "ACTIVE"})
