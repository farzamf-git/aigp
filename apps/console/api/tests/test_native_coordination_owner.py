"""Controlled native-owner gates: actual signatures, no AWS calls or certification."""

from __future__ import annotations

import base64
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_approved_application_onboarding import (
    KEY_ARN,
    native_fixture,
    store,
)
from apps.console.api.tests.test_onboarding_coordination import (
    AUTHORIZE_ACTION,
    SCOPE,
    Scenario,
    assert_original_unchanged,
    envelope,
    principal,
)
from aigp_console_api.onboarding import coordination_maintenance as maintenance_module
from aigp_console_api.onboarding.attestations import dsse_pae
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationMaintenanceManifest,
)
from aigp_console_api.onboarding.coordination_maintenance import (
    STATUS_KIND,
    CoordinationMaintenanceService,
    MaintenanceHoldStatus,
    MaintenanceOwnerVerification,
    MaintenancePermit,
)
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    EffectRecord,
    TargetFence,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Write
from aigp_console_api.providers.aws import coordination_owner as owner_module
from aigp_console_api.providers.aws.application_onboarding import ApprovedApplicationComposition
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.coordination_owner import (
    OWNER_EVIDENCE_KIND,
    OWNER_GRANT_USE_KIND,
    OWNER_PAYLOAD_TYPE,
    ApprovedCoordinationPolicy,
    NativeCoordinationOwnerPort,
    NativeCoordinationOwnerStatement,
    NativeCoordinationPublicationPayload,
    NativeCoordinationPublishedEvidence,
    NativeCoordinationReadPin,
    coordination_policy_digest,
    native_read_projection,
    owner_grant_use_ref,
)

ACCOUNT = "123456789012"
REGION = "us-west-2"
OWNER_KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/22222222-2222-2222-2222-222222222222"
GATEWAY = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/controlled-shared"
TOOL = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:controlled-tool"
WRITER = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:controlled-receiver"
POOL = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/us-west-2_controlled"
TABLE = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/controlled-accounting"
OPERATION = "read_report"
CLIENT = "controlledclient1"
OLD_SOURCE = content_digest({"source_revision": "a" * 40, "sdk_release_ref": "sdk-release:original"})


class OwnerSigningKms:
    """A separate platform key; verification executes actual ECDSA."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.enabled = True
        self.calls = []

    def describe_key(self, **args):
        assert args == {"KeyId": OWNER_KEY}
        self.calls.append(("describe_key", args))
        return {"KeyMetadata": {
            "Arn": OWNER_KEY, "KeyState": "Enabled" if self.enabled else "Disabled",
            "KeyUsage": "SIGN_VERIFY", "SigningAlgorithms": ["ECDSA_SHA_256"],
        }}

    def verify(self, **args):
        assert set(args) == {"KeyId", "Message", "MessageType", "Signature", "SigningAlgorithm"}
        assert args["KeyId"] == OWNER_KEY
        assert args["MessageType"] == "DIGEST" and args["SigningAlgorithm"] == "ECDSA_SHA_256"
        self.calls.append(("verify", args))
        self.key.public_key().verify(
            args["Signature"], args["Message"], ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return {"SignatureValid": True, "KeyId": OWNER_KEY, "SigningAlgorithm": "ECDSA_SHA_256"}


class ClosedNativeClients:
    """Require exact approved APIs, keys and projections; never a generic AWS mock."""

    def __init__(self, pins):
        self.pins = pins
        self.calls = []
        self.after_read = None
        self.views = {
            TOOL: {
                "FunctionArn": TOOL, "CodeSha256": "controlled-source-code",
                "Runtime": "python3.11", "Architectures": ["arm64"],
                "State": "Active", "LastUpdateStatus": "Successful", "Timeout": 30,
                "Layers": [{"Arn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:layer:Approved:1"}],
                "Environment": {"Variables": {"APPROVED_REFERENCE": "configuration:current"}},
                "Description": "irrelevant provider field",
            },
            WRITER: {
                "FunctionArn": WRITER, "CodeSha256": "controlled-receiver-code",
                "Runtime": "python3.11", "Architectures": ["arm64"],
                "State": "Active", "LastUpdateStatus": "Successful", "Timeout": 60,
                "Layers": [], "Environment": {"Variables": {"MODE": "reviewed"}},
            },
            GATEWAY: {
                "gatewayArn": GATEWAY, "gatewayId": "controlled-shared", "status": "READY",
                "roleArn": f"arn:aws:iam::{ACCOUNT}:role/controlled-shared",
                "authorizerType": "CUSTOM_JWT", "authorizerConfiguration": {
                    "customJWTAuthorizer": {"allowedClients": [CLIENT]}},
                "interceptorConfigurations": [{"interceptionPoints": ["REQUEST"]}],
                "policyEngineConfiguration": {"mode": "ENFORCE"},
                "protocolType": "MCP", "protocolConfiguration": {},
                "gatewayUrl": "https://not-returned.invalid",
            },
            POOL: {"UserPoolClient": {
                "UserPoolId": "us-west-2_controlled", "ClientId": CLIENT,
                "AllowedOAuthFlows": ["client_credentials"],
                "AllowedOAuthScopes": ["shared/read"], "AllowedOAuthFlowsUserPoolClient": True,
                "SupportedIdentityProviders": ["COGNITO"], "ExplicitAuthFlows": [],
                "ClientSecret": "must-never-escape",
            }},
            TABLE: {"Item": {
                "PK": {"S": "scope:" + SCOPE}, "SK": {"S": "operation:original"},
                "scope_ref": {"S": SCOPE}, "state": {"S": "committed"},
                "amount": {"N": "0.160005"}, "outcome": {"S": "UNKNOWN"},
                "unprojected_payload": {"S": "must-never-escape"},
            }},
        }
        self.item_views = {
            (pin.resource_arn, tuple(sorted(pin.item_key.items()))): self.views[TABLE]
            for pin in pins if pin.kind == "dynamodb-item"
        }

    def _return(self, resource):
        value = deepcopy(self.views[resource])
        if self.after_read is not None:
            self.after_read(resource)
        return value

    def get_function_configuration(self, **args):
        assert set(args) == {"FunctionName"} and args["FunctionName"] in {TOOL, WRITER}
        self.calls.append(("get_function_configuration", deepcopy(args)))
        return self._return(args["FunctionName"])

    def get_gateway(self, **args):
        assert args == {"gatewayIdentifier": "controlled-shared"}
        self.calls.append(("get_gateway", args))
        return self._return(GATEWAY)

    def describe_user_pool_client(self, **args):
        assert args == {"UserPoolId": "us-west-2_controlled", "ClientId": CLIENT}
        self.calls.append(("describe_user_pool_client", args))
        return self._return(POOL)

    def get_item(self, **args):
        pin = next(pin for pin in self.pins if (
            pin.kind == "dynamodb-item" and pin.resource_arn == args["TableName"]
            and {name: {"S": value} for name, value in pin.item_key.items()} == args["Key"]))
        names = {f"#p{i}": value for i, value in enumerate(pin.attribute_names)}
        assert args == {
            "TableName": pin.resource_arn,
            "Key": {name: {"S": value} for name, value in pin.item_key.items()},
            "ConsistentRead": True, "ProjectionExpression": ",".join(names),
            "ExpressionAttributeNames": names,
        }
        self.calls.append(("get_item", deepcopy(args)))
        if pin.resource_arn == TABLE and "PK" in pin.item_key:
            return self._return(TABLE)
        value = deepcopy(self.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))])
        if self.after_read is not None:
            self.after_read(pin.resource_arn)
        return value

    def result_for(self, pin):
        if pin.kind == "dynamodb-item":
            return self.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))]
        return self.views[pin.resource_arn]


def pins():
    return tuple(NativeCoordinationReadPin.model_validate(value) for value in (
        dict(ref="native:tool", kind="lambda", purpose="tool-runtime", resource_arn=TOOL),
        dict(ref="native:client", kind="cognito-client", purpose="workload-identity",
             resource_arn=POOL, client_id=CLIENT),
        dict(ref="native:route", kind="gateway", purpose="shared-route", resource_arn=GATEWAY),
        dict(ref="native:writer", kind="lambda", purpose="writer-exclusion", resource_arn=WRITER),
        dict(ref="native:obligation", kind="dynamodb-item", purpose="legacy-financial-obligation",
             resource_arn=TABLE, item_key={"PK": "scope:" + SCOPE, "SK": "operation:original"},
             partition_key_name="PK",
             attribute_names=("PK", "SK", "scope_ref", "state", "amount", "outcome")),
    ))


def acceptance(binding):
    return CoordinationBinding(
        domain="application-acceptance", security_domain_ref=binding.security_domain_ref,
        application_ref=binding.application_ref, environment=binding.environment,
        scope_ref=binding.scope_ref, shared_resource_ref=GATEWAY,
        workload_client_ref="workload-client:" + content_digest({
            "issuer": f"https://cognito-idp.{REGION}.amazonaws.com/us-west-2_controlled",
            "client_id": CLIENT,
        })[7:],
        tool_binding_ref="tool-binding:" + content_digest({
            "tool_lambda_arn": TOOL, "raw_tool_operation": OPERATION,
        })[7:],
    )


def policy_for(binding, legacy, *, effect_kind="approved-native", source_artifact=None):
    return ApprovedCoordinationPolicy(
        policy_ref="coordination-policy:controlled", effect_kind=effect_kind,
        acceptance_binding=acceptance(binding), owner_ref="owner:controlled-platform",
        owner_evidence_ref="owner-evidence:controlled-current",
        owner_signers=({"key_arn": OWNER_KEY, "signer_ref": "signer:platform-owner",
                        "signing_algorithm": "ECDSA_SHA_256"},),
        legacy_scope_ref=legacy.legacy_scope_ref, legacy_operation_ref=legacy.operation_ref,
        legacy_effect_ref=legacy.effect_ref, legacy_snapshot_digest=legacy.digest,
        legacy_source_digest=OLD_SOURCE,
        legacy_source_artifact=source_artifact or legacy.payload_artifact,
        legacy_payload_digest=legacy.payload_artifact.digest,
        tool_operation=OPERATION, read_pins=pins(),
    )


def approved_with_policy(base, policy):
    actions = {
        "lambda": "lambda:GetFunctionConfiguration", "gateway": "bedrock-agentcore:GetGateway",
        "cognito-client": "cognito-idp:DescribeUserPoolClient", "dynamodb-item": "dynamodb:GetItem",
    }
    values = base.model_dump(mode="json")
    values.update(
        application_ref=policy.acceptance_binding.application_ref,
        environment=policy.acceptance_binding.environment,
        scope_ref=policy.acceptance_binding.scope_ref,
        allowed_target_identities=[*base.allowed_target_identities, policy.acceptance_binding.identity],
        coordination_policies=[policy.model_dump(mode="json")],
        native_permissions=[
            dict(permission_ref="permission:" + pin.ref, actions=[actions[pin.kind]],
                 resource_arns=[pin.resource_arn], **(
                     {"dynamodb_isolation": "exact-partitions",
                      "leading_keys": [pin.item_key[pin.partition_key_name]]}
                     if pin.kind == "dynamodb-item" else {}))
            for pin in policy.read_pins
        ],
    )
    return ApprovedApplicationAdapter.model_validate(values)


class MaintenanceOwner:
    """Produces closed owner facts; the actual service performs hold/release/CAS."""

    def __init__(self, fixture):
        self.fixture = fixture

    def approve(self, binding, review, manifest):
        f, now = self.fixture, datetime.now(UTC)
        participants = (f.scenario.acceptance,)
        return MaintenancePermit(
            scope_ref=binding.scope_ref, owner_ref=review.owner_evidence.owner_ref,
            owner_grant_ref="owner-grant:controlled-maintenance",
            infrastructure_binding=manifest.infrastructure_binding,
            manifest_digest=content_digest(manifest), legacy_snapshot_digest=review.legacy.digest,
            participating_bindings=participants, inventory_digest=content_digest(participants),
            inventory_complete=True, owner_authority_current=True,
            participating_writers_excluded=True, source_digest=f.source_digest,
            current_configuration_digest=manifest.before_configuration_digest,
            evidence_artifact=f.scenario.owner_artifact,
            read_set=review.owner_evidence.read_set, not_before=now,
            expires_at=now + timedelta(minutes=2),
        )

    def verify(self, binding, review, hold, status, fence):
        f, now = self.fixture, datetime.now(UTC)
        return MaintenanceOwnerVerification(
            scope_ref=binding.scope_ref, hold_ref=hold.ref, hold_digest=hold.hold_digest,
            hold_status_revision=status.revision, infrastructure_fence_revision=fence.revision,
            manifest_digest=content_digest(hold.manifest), legacy_snapshot_digest=review.legacy.digest,
            inventory_digest=hold.permit.inventory_digest,
            infrastructure_binding=hold.manifest.infrastructure_binding,
            owner_ref=hold.permit.owner_ref, owner_grant_ref="owner-grant:controlled-release",
            source_digest=f.source_digest,
            configuration_digest=hold.manifest.expected_configuration_digest,
            invariant_digest=hold.manifest.invariant_digest,
            provider_readback_verified=True, owner_authority_current=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, evidence_artifact=f.scenario.owner_artifact,
            read_set=review.owner_evidence.read_set, observed_at=now,
            expires_at=now + timedelta(minutes=2), not_before=now,
            permission_expires_at=now + timedelta(minutes=2),
        )


class NativeOwnerFixture:
    def __init__(self, *, multiple_policies=False, counters=None):
        self.scenario = Scenario()
        s = self.scenario
        # The original target remains a shared resource; only the new identity
        # uses the approved client/tool partition. No historical model gains fields.
        del s.repository.records[(TARGET_SCOPE, "target", s.old_fence.ref)]
        s.old_fence = s.old_fence.model_copy(update={"ref": target_fence_ref(GATEWAY)})
        s.repository.insert(TARGET_SCOPE, "target", s.old_fence.ref, s.old_fence)
        s.original_records = dict(s.repository.records)
        s.acceptance = acceptance(s.binding)
        self.legacy = s.coordination._legacy(
            s.binding, s.old_operation.ref, s.old_effect.ref, GATEWAY)
        self.policy = policy_for(
            s.binding, self.legacy, effect_kind="controlled-acceptance-v2",
            source_artifact=s.old_snapshot.canonical_artifact)
        if counters is not None:
            self.policy = self.policy.model_copy(update={
                "read_pins": (*self.policy.read_pins, *(
                    NativeCoordinationReadPin(
                        ref=value.pin_ref, kind="dynamodb-item", purpose="legacy-financial-obligation",
                        resource_arn=value.table_arn, item_key=value.key, partition_key_name="pk",
                        attribute_names=tuple(sorted(value.projection)),
                    ) for value in counters)),
            })
        actual = native_fixture()
        self.source_composition, self.source_binding = actual[3], actual[5][0]
        self.source_entry = self.source_composition.entry(self.source_binding)
        self.source_kms = actual[7]
        self.manifest = self.source_composition.manifest(self.source_binding, self.source_entry)
        self.source_digest = content_digest(self.manifest.source_binding)
        self.approved = approved_with_policy(actual[8][0][0], self.policy)
        if multiple_policies:
            second_client = "controlledclient2"
            second_binding = self.policy.acceptance_binding.model_copy(update={
                "workload_client_ref": "workload-client:" + content_digest({
                    "issuer": f"https://cognito-idp.{REGION}.amazonaws.com/us-west-2_controlled",
                    "client_id": second_client,
                })[7:],
            })
            self.second_policy = self.policy.model_copy(update={
                "policy_ref": "coordination-policy:second-tool-route",
                "effect_kind": "controlled-acceptance-v3",
                "owner_evidence_ref": "owner-evidence:second-tool-route",
                "acceptance_binding": second_binding,
                "read_pins": tuple(
                    pin.model_copy(update={"client_id": second_client})
                    if pin.kind == "cognito-client" else pin
                    for pin in self.policy.read_pins),
            })
            self.approved = ApprovedApplicationAdapter.model_validate({
                **self.approved.model_dump(mode="json"),
                "coordination_policies": (self.policy, self.second_policy),
                "allowed_target_identities": (
                    *self.approved.allowed_target_identities, second_binding.identity),
            })
        self.entry = {"approved": self.approved}
        self.kms = OwnerSigningKms()
        self.native = ClosedNativeClients(self.policy.read_pins)
        if counters is not None:
            for baseline in counters:
                self.native.item_views[(baseline.table_arn, tuple(sorted(baseline.key.items())))] = {
                    "Item": deepcopy(baseline.projection)}
        self.composition = SimpleNamespace(
            repository=s.repository, service=s.service, coordination=s.coordination,
            entry=self.get_entry, manifest=self.current_manifest,
        )
        self.port = NativeCoordinationOwnerPort(self.composition, clients={
            ("kms", REGION): self.kms,
            ("lambda", REGION): self.native,
            ("bedrock-agentcore-control", REGION): self.native,
            ("cognito-idp", REGION): self.native,
            ("dynamodb", REGION): self.native,
        })
        s.port.review_changes.update(
            infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure", security_domain_ref=s.binding.security_domain_ref,
                shared_resource_ref=GATEWAY),
            source_digest=self.source_digest, current_configuration_digest=content_digest(self.approved),
        )
        self.review = s.coordination.create_review(
            s.binding, s.user, "maintenance-review",
            s.review_envelope(legacy_target_identity=GATEWAY))
        self.maintenance_manifest = CoordinationMaintenanceManifest(
            infrastructure_binding=self.review.owner_evidence.infrastructure_binding,
            legacy_snapshot_digest=self.legacy.digest,
            manifest_artifact=s.artifact("bounded-maintenance", {"fields": ["/interceptors"]}),
            resource_refs=(GATEWAY,), permitted_operation_codes=("update-receiver",),
            changed_field_paths=("/interceptors",),
            before_configuration_digest=content_digest(self.approved),
            expected_configuration_digest=content_digest(self.approved),
            invariant_digest=content_digest({"preserved_ceiling": "0.160005", "outcome": "UNKNOWN"}),
        )
        self.maintenance = CoordinationMaintenanceService(
            s.coordination, owner_port=MaintenanceOwner(self))
        self.hold = self.maintenance.acquire(s.binding, self.review.ref, self.maintenance_manifest)
        self.release = self.maintenance.release(s.binding, self.hold.ref)
        now = datetime.now(UTC)
        digests = {
            pin.ref: content_digest(native_read_projection(pin, self.native.result_for(pin)))
            for pin in self.policy.read_pins
        }
        self.statement = NativeCoordinationOwnerStatement(
            schema_version="aigp.coordination-owner-statement.v2",
            policy_digest=coordination_policy_digest(self.policy),
            legacy_source_digest=self.policy.legacy_source_digest,
            legacy_source_artifact_digest=self.policy.legacy_source_artifact.digest,
            legacy_payload_digest=self.policy.legacy_payload_digest,
            effect_class="bounded-read-only-application-acceptance", original_outcome="unresolved",
            obligations_inventory_digest=content_digest(tuple(
                (pin, digests[pin.ref]) for pin in self.policy.read_pins
                if pin.purpose == "legacy-financial-obligation")),
            maintenance_verification_ref=self.release.ref,
            maintenance_invariant_digest=self.maintenance_manifest.invariant_digest,
            participating_writer_inventory_digest=self.hold.permit.inventory_digest,
            read_pins_digest=content_digest(self.policy.read_pins), native_read_digests=digests,
            owner_ref=self.policy.owner_ref, owner_grant_ref="owner-grant:acceptance",
            not_before=now - timedelta(seconds=1), expires_at=now + timedelta(minutes=2),
        )
        self.evidence = self.publish(self.statement)

    def get_entry(self, binding):
        assert binding == self.scenario.binding
        return self.entry

    def current_manifest(self, binding, entry):
        assert binding == self.scenario.binding and entry is self.entry
        # Exercise the real source trust path with its distinct local source key.
        return self.source_composition.manifest(self.source_binding, self.source_entry)

    def artifact(self, statement, *, key=None, key_id=OWNER_KEY):
        payload = canonical_bytes(statement)
        signature = (key or self.kms.key).sign(dsse_pae(OWNER_PAYLOAD_TYPE, payload), ec.ECDSA(hashes.SHA256()))
        return store(self.scenario.repository, SCOPE, {
            "payloadType": OWNER_PAYLOAD_TYPE, "payload": base64.b64encode(payload).decode(),
            "signatures": [{"keyid": key_id, "sig": base64.b64encode(signature).decode()}],
        }, schema="schema:coordination-owner-envelope")

    def publish(self, statement, *, key=None, key_id=OWNER_KEY):
        artifact = self.artifact(statement, key=key, key_id=key_id)
        return self.port.publish(self.scenario.binding, self.scenario.user,
            "publish-" + artifact.digest[7:], envelope(NativeCoordinationPublicationPayload, {
                "policy_ref": self.policy.policy_ref, "evidence_artifact": artifact,
            }))

    def replace_evidence(self, statement=None, *, key=None, key_id=OWNER_KEY):
        statement = statement or self.statement
        artifact = self.artifact(statement, key=key, key_id=key_id)
        self.evidence = self.evidence.model_copy(update={
            "evidence_artifact": artifact, "statement_digest": content_digest(statement)})
        self.scenario.repository.records[(SCOPE, OWNER_EVIDENCE_KIND, self.evidence.ref)] = (
            canonical_bytes(self.evidence))

    def current(self):
        return self.port._current(self.scenario.binding, self.entry, self.policy)


def test_signed_platform_owner_independent_of_source_trust_and_actual_released_hold():
    f = NativeOwnerFixture()
    statement, source, _, evidence = f.current()
    assert statement.original_outcome == "unresolved" and source == f.source_digest
    assert evidence.ref == f.policy.owner_evidence_ref
    assert f.source_kms.requests and f.kms.calls
    assert f.source_kms.key.public_key().public_numbers() != f.kms.key.public_key().public_numbers()
    assert {call[0] for call in f.native.calls} == {
        "get_function_configuration", "get_gateway", "describe_user_pool_client", "get_item"}
    assert_original_unchanged(f.scenario)


def test_signed_native_owner_drives_core_review_authorization_and_atomic_dispatch_gate():
    f = NativeOwnerFixture()
    s = f.scenario
    prior_resolver = s.service.read_set_resolver

    def resolve(binding, subject):
        if subject.subject_kind in {"approved-coordination-policy", OWNER_EVIDENCE_KIND}:
            return f.port.resolve_read_subject(binding, subject)
        return prior_resolver(binding, subject)

    s.service.read_set_resolver = resolve
    s.coordination.owner_port = f.port
    review = s.coordination.create_review(
        s.binding, s.user, "native-owner-review", s.review_envelope(legacy_target_identity=GATEWAY))
    plan = s.ready_plan(review)
    authorization = s.authorize(plan, review)
    operation, effect, grant = s.new_execution(plan)
    checks = s.coordination.dispatch_checks(s.binding, plan, operation, effect, grant)
    s.repository.transaction(checks)
    assert authorization.owner_grant.owner_grant_ref == f.statement.owner_grant_ref
    assert review.owner_evidence.maintenance_verification_ref == f.release.ref
    assert review.owner_evidence.original_outcome == "unresolved"
    assert any(check.kind == "snapshot" and check.ref == s.old_snapshot.ref for check in checks)
    assert any(check.kind == "target" and check.ref == f.hold.infrastructure_fence_ref for check in checks)
    assert not s.repository.get(SCOPE, "effect", effect.ref, EffectRecord)
    assert_original_unchanged(s)
    view = native_read_projection(
        next(pin for pin in f.policy.read_pins if pin.kind == "cognito-client"), f.native.views[POOL])
    assert "ClientSecret" not in canonical_bytes(view).decode()
    assert "must-never-escape" not in canonical_bytes(view).decode()
    financial_view = native_read_projection(f.policy.read_pins[-1], f.native.views[TABLE])
    assert "unprojected_payload" not in financial_view
    lambda_view = native_read_projection(f.policy.read_pins[0], f.native.views[TOOL])
    assert "Environment" not in lambda_view and "Description" not in lambda_view
    proof = f.port.review(f.scenario.binding, f.legacy, f.policy.acceptance_binding)
    assert proof.original_outcome == "unresolved" and proof.classification_verified
    assert proof.maintenance_verification_ref == f.release.ref
    assert_original_unchanged(f.scenario)


def test_two_approved_client_partitions_select_only_exact_requested_owner_policy():
    f = NativeOwnerFixture(multiple_policies=True)
    s = f.scenario
    _, selected = f.port._policy(s.binding, requested=f.policy.acceptance_binding)
    assert selected == f.policy
    proof = f.port.review(s.binding, f.legacy, f.policy.acceptance_binding)
    assert proof.acceptance_binding == f.policy.acceptance_binding
    assert proof.evidence_artifact == f.evidence.evidence_artifact
    _, second = f.port._policy(s.binding, requested=f.second_policy.acceptance_binding)
    assert second == f.second_policy
    # The second approved route has no published proof. It cannot borrow the
    # first client's evidence or fall back to an arbitrary deployment entry.
    with pytest.raises(ValueError, match="Published current owner evidence"):
        f.port.review(s.binding, f.legacy, f.second_policy.acceptance_binding)
    foreign = f.policy.acceptance_binding.model_copy(
        update={"workload_client_ref": "workload-client:unapproved"})
    with pytest.raises(ValueError, match="exact deployment-approved"):
        f.port._policy(s.binding, requested=foreign)
    with pytest.raises(ValueError, match="exact deployment-approved"):
        f.port._policy(s.binding)
    assert_original_unchanged(s)


@pytest.mark.parametrize("change", ["missing-evidence", "foreign-evidence", "missing-artifact",
                                    "foreign-artifact", "disabled-current-source"])
def test_native_owner_requires_scoped_published_evidence_and_current_independent_source(change):
    f = NativeOwnerFixture()
    repository = f.scenario.repository
    evidence_key = (SCOPE, OWNER_EVIDENCE_KIND, f.evidence.ref)
    artifact_key = (SCOPE, f.evidence.evidence_artifact.artifact_ref)
    if change == "missing-evidence":
        del repository.records[evidence_key]
    elif change == "foreign-evidence":
        repository.records[("application-environment:foreign", *evidence_key[1:])] = (
            repository.records.pop(evidence_key))
    elif change == "missing-artifact":
        del repository.artifacts[artifact_key]
    elif change == "foreign-artifact":
        repository.artifacts[("application-environment:foreign", artifact_key[1])] = (
            repository.artifacts.pop(artifact_key))
    else:
        f.source_kms.enabled = False
    with pytest.raises((ValueError, HTTPException)):
        f.current()
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("kind", ["source-key", "wrong-owner-key", "disabled-owner-key", "signature-tamper"])
def test_application_source_trust_never_confers_owner_authority(kind):
    f = NativeOwnerFixture()
    if kind == "source-key":
        f.replace_evidence(key=f.source_kms.key, key_id=KEY_ARN)
    elif kind == "wrong-owner-key":
        f.replace_evidence(key=ec.generate_private_key(ec.SECP256R1()))
    elif kind == "disabled-owner-key":
        f.kms.enabled = False
    else:
        altered = f.statement.model_copy(update={"owner_grant_ref": "owner-grant:tampered"})
        artifact = f.artifact(f.statement)
        raw = f.scenario.repository.get_artifact(SCOPE, artifact)
        import json
        value = json.loads(raw)
        value["payload"] = base64.b64encode(canonical_bytes(altered)).decode()
        altered_artifact = store(f.scenario.repository, SCOPE, value)
        f.evidence = f.evidence.model_copy(update={
            "evidence_artifact": altered_artifact, "statement_digest": content_digest(altered)})
        f.scenario.repository.records[(SCOPE, OWNER_EVIDENCE_KIND, f.evidence.ref)] = (
            canonical_bytes(f.evidence))
    with pytest.raises(ValueError, match="trusted owner signature"):
        f.current()
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("field,value", [
    ("legacy_source_digest", content_digest("foreign-original-source")),
    ("legacy_payload_digest", content_digest("foreign-original-payload")),
    ("legacy_source_artifact_digest", content_digest("foreign-original-archive")),
    ("policy_digest", content_digest("foreign-policy")),
    ("owner_ref", "owner:application-publisher"),
    ("obligations_inventory_digest", content_digest("omitted-obligation")),
    ("read_pins_digest", content_digest("modified-pins")),
])
def test_even_a_trusted_signature_cannot_rebind_original_source_payload_or_obligations(field, value):
    f = NativeOwnerFixture()
    f.replace_evidence(f.statement.model_copy(update={field: value}))
    with pytest.raises(ValueError, match="exact reviewed evidence"):
        f.current()
    assert not f.native.calls


@pytest.mark.parametrize("change", [
    {"original_outcome": "failed"},
    {"effect_class": "shared-infrastructure-mutation"},
    {"business_verified": True},
    {"expires_at": datetime.now(UTC) + timedelta(days=1)},
])
def test_owner_statement_cannot_claim_business_resolution_or_unbounded_authority(change):
    f = NativeOwnerFixture()
    values = f.statement.model_dump(mode="json")
    values.update(change)
    f.replace_evidence(values)
    with pytest.raises(ValueError):
        f.current()
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", ["source-revision", "sdk-release", "snapshot-digest",
                                    "missing-archive", "archive-tamper", "foreign-archive"])
def test_native_owner_checks_original_source_snapshot_and_original_archive_in_old_scope(change):
    f = NativeOwnerFixture()
    s = f.scenario
    if change in {"source-revision", "sdk-release", "snapshot-digest"}:
        update = {
            "source-revision": {"source_revision": "b" * 40},
            "sdk-release": {"sdk_release_ref": "sdk-release:foreign"},
            "snapshot-digest": {"snapshot_digest": content_digest("foreign-snapshot")},
        }[change]
        old = s.old_snapshot.model_copy(update=update)
        s.repository.records[(SCOPE, "snapshot", old.ref)] = canonical_bytes(old)
    else:
        artifact = f.policy.legacy_source_artifact
        key = (SCOPE, artifact.artifact_ref)
        if change == "missing-archive":
            del s.repository.artifacts[key]
        elif change == "archive-tamper":
            s.repository.artifacts[key] = b"modified-original-archive"
        else:
            original = s.repository.artifacts.pop(key)
            s.repository.artifacts[("application-environment:foreign", artifact.artifact_ref)] = original
    with pytest.raises((ValueError, HTTPException)):
        f.port.review(s.binding, f.legacy, f.policy.acceptance_binding)
    assert not f.native.calls


def test_mutually_signed_wrong_historical_source_identity_is_not_an_owner_override():
    f = NativeOwnerFixture()
    f.policy = f.policy.model_copy(update={"legacy_source_digest": content_digest("wrong-original")})
    f.entry["approved"] = f.approved.model_copy(update={"coordination_policies": (f.policy,)})
    with pytest.raises(ValueError, match="original source identity"):
        f.port.review(f.scenario.binding, f.legacy, f.policy.acceptance_binding)
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", ["scope", "operation", "effect", "payload"])
def test_native_review_requires_exact_legacy_snapshot_and_original_payload(change):
    f = NativeOwnerFixture()
    update = {
        "scope": {"legacy_scope_ref": "application-environment:foreign"},
        "operation": {"operation_ref": "operation:foreign"},
        "effect": {"effect_ref": "effect:foreign"},
        "payload": {"payload_artifact": f.scenario.new_payload},
    }[change]
    with pytest.raises(ValueError, match="original immutable attempt"):
        f.port.review(f.scenario.binding, f.legacy.model_copy(update=update), f.policy.acceptance_binding)
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", ["missing", "amount", "scope", "outcome", "state", "key"])
def test_original_unknown_financial_obligation_must_remain_exact_and_scoped(change):
    f = NativeOwnerFixture()
    if change == "missing":
        f.native.views[TABLE] = {}
    else:
        field, value = {
            "amount": ("amount", {"N": "0"}),
            "scope": ("scope_ref", {"S": "application-environment:foreign"}),
            "outcome": ("outcome", {"S": "success"}),
            "state": ("state", {"S": "released"}),
            "key": ("PK", {"S": "scope:foreign"}),
        }[change]
        f.native.views[TABLE]["Item"][field] = value
    with pytest.raises(ValueError):
        f.current()
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("resource,field,value", [
    (TOOL, "Timeout", 900), (TOOL, "CodeSha256", "unreviewed-code"),
    (TOOL, "State", "Pending"), (TOOL, "LastUpdateStatus", "Failed"),
    (WRITER, "Environment", {"Variables": {"MODE": "unreviewed"}}),
    (GATEWAY, "policyEngineConfiguration", {"mode": "LOG_ONLY"}),
    (GATEWAY, "status", "CREATING"),
])
def test_current_tool_and_writer_limits_and_governance_are_pinned(resource, field, value):
    f = NativeOwnerFixture()
    f.native.views[resource][field] = value
    with pytest.raises(ValueError):
        f.current()
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", [
    "missing", "held-again", "release-outside-window", "wrong-source", "wrong-config",
])
def test_signed_receipt_reference_requires_actual_current_verified_maintenance(change):
    f = NativeOwnerFixture()
    s = f.scenario
    if change == "missing":
        del s.repository.records[(SCOPE, "coordination-maintenance-release", f.release.ref)]
    elif change == "held-again":
        status_ref = f.maintenance._status_ref(f.hold.ref)
        status = s.repository.get(SCOPE, STATUS_KIND, status_ref, MaintenanceHoldStatus)
        s.repository.replace(SCOPE, STATUS_KIND, status_ref,
            changed(status, "actor:controlled", state="held", release_ref=None), status.revision)
    else:
        updates = {
            "release-outside-window": {
                "observed_at": f.release.created_at - timedelta(minutes=3),
                "expires_at": f.release.created_at - timedelta(minutes=1)},
            "wrong-source": {"source_digest": content_digest("other-source")},
            "wrong-config": {"configuration_digest": content_digest("other-config")},
        }[change]
        release = f.release.model_copy(update={"verification": f.release.verification.model_copy(update=updates)})
        s.repository.records[(SCOPE, "coordination-maintenance-release", release.ref)] = (
            canonical_bytes(release))
    with pytest.raises((ValueError, HTTPException)):
        f.current()
    assert not f.native.calls
    assert_original_unchanged(s)


def historical_release_with_fresh_owner(f, monkeypatch):
    """Advance trusted clocks; only a separately signed current owner proof is new."""
    now = datetime.now(UTC) + timedelta(hours=1)

    class CurrentDatetime(datetime):
        @classmethod
        def now(cls, zone):
            assert zone == UTC
            return cls.fromisoformat(now.isoformat())

    monkeypatch.setattr(maintenance_module, "datetime", CurrentDatetime)
    monkeypatch.setattr(owner_module, "datetime", CurrentDatetime)
    f.replace_evidence(f.statement.model_copy(update={
        "owner_grant_ref": "owner-grant:fresh-independent-after-release",
        "not_before": now - timedelta(seconds=1),
        "expires_at": now + timedelta(minutes=2),
    }))
    assert now > f.release.verification.expires_at
    assert now > f.release.verification.permission_expires_at
    return now


def test_historical_release_requires_separate_current_owner_signature_and_actual_native_reads(
    monkeypatch,
):
    f = NativeOwnerFixture()
    now = historical_release_with_fresh_owner(f, monkeypatch)
    before = dict(f.scenario.repository.records)
    statement, source, observed_at, _ = f.current()
    assert statement.owner_grant_ref != f.release.verification.owner_grant_ref
    assert statement.not_before <= observed_at == now < statement.expires_at
    assert source == f.source_digest
    assert {call[0] for call in f.native.calls} == {
        "get_function_configuration", "get_gateway", "describe_user_pool_client", "get_item"}
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("window", ["expired", "not-yet-current"])
def test_historical_release_never_supplies_current_owner_permission(window, monkeypatch):
    f = NativeOwnerFixture()
    now = historical_release_with_fresh_owner(f, monkeypatch)
    updates = (
        {"not_before": now - timedelta(minutes=1), "expires_at": now}
        if window == "expired" else
        {"not_before": now + timedelta(seconds=1), "expires_at": now + timedelta(minutes=2)}
    )
    f.replace_evidence(f.statement.model_copy(update=updates))
    before = dict(f.scenario.repository.records)
    with pytest.raises(ValueError, match="expired or not current"):
        f.current()
    assert not f.native.calls
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_historical_release_does_not_hide_current_provider_drift(monkeypatch):
    f = NativeOwnerFixture()
    historical_release_with_fresh_owner(f, monkeypatch)
    f.native.views[GATEWAY]["policyEngineConfiguration"] = {"mode": "LOG_ONLY"}
    before = dict(f.scenario.repository.records)
    with pytest.raises(ValueError, match="fingerprint changed"):
        f.current()
    assert f.native.calls
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_permission_expiring_during_independent_native_reads_is_not_extended(monkeypatch):
    f = NativeOwnerFixture()
    now = datetime.now(UTC)
    f.replace_evidence(f.statement.model_copy(update={
        "not_before": now - timedelta(seconds=1), "expires_at": now + timedelta(seconds=1)}))
    clock = {"now": now}

    class ControlledDatetime:
        @staticmethod
        def now(zone):
            assert zone == UTC
            return clock["now"]

    monkeypatch.setattr(owner_module, "datetime", ControlledDatetime)
    f.native.after_read = lambda _: clock.update(now=now + timedelta(seconds=2))
    with pytest.raises(ValueError, match="expired during"):
        f.current()
    assert f.native.calls
    assert_original_unchanged(f.scenario)


def test_detached_immutable_evidence_breaks_config_reference_cycle_and_cannot_be_republished():
    f = NativeOwnerFixture()
    policy_bytes, authority_bytes = canonical_bytes(f.policy), canonical_bytes(f.approved)
    first = f.evidence
    newer = f.statement.model_copy(update={"owner_grant_ref": "owner-grant:fresh-independent"})
    artifact = f.artifact(newer)
    assert artifact.digest != first.evidence_artifact.digest
    assert canonical_bytes(f.policy) == policy_bytes
    assert canonical_bytes(f.approved) == authority_bytes
    with pytest.raises(HTTPException) as error:
        f.publish(newer)
    assert error.value.status_code == 409
    stored = f.scenario.repository.get(SCOPE, OWNER_EVIDENCE_KIND, first.ref,
                                       NativeCoordinationPublishedEvidence)
    assert stored == first
    assert_original_unchanged(f.scenario)


def refresh(f, statement, *, key="controlled-refresh", revision=None):
    descriptor = f.artifact(statement)
    return f.port.publish(f.scenario.binding, f.scenario.user, key,
        envelope(NativeCoordinationPublicationPayload, {
            "policy_ref": f.policy.policy_ref, "evidence_artifact": descriptor,
        }, subject=f.evidence.ref,
            revision=f.evidence.revision if revision is None else revision))


def next_statement(f, grant="owner-grant:independently-refreshed", **values):
    return f.statement.model_copy(update={
        "owner_grant_ref": grant,
        "not_before": f.statement.not_before + timedelta(milliseconds=100),
        **values,
    })


def test_owner_publication_inventory_serves_exact_bytes_through_normal_http_read():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.onboarding.routes import register_onboarding_routes
    from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key, header
    from aigp_console_api.onboarding_contracts import ScopeBindingIndex

    f = NativeOwnerFixture()
    s = f.scenario
    ref = binding_key(s.binding.application_ref, s.binding.environment)
    index = ScopeBindingIndex(
        **header(ref, INDEX_SCOPE, "actor:controlled"),
        application_ref=s.binding.application_ref, environment=s.binding.environment,
        environment_binding_ref=s.binding.ref, binding_scope_ref=SCOPE)
    s.repository.insert(INDEX_SCOPE, "binding-index", ref, index)
    app = FastAPI()
    register_onboarding_routes(app, s.service)
    reader = principal(("onboarding:read", "onboarding:artifact:read"))
    app.dependency_overrides[resolve_principal] = lambda: reader
    path = ("/v1/onboarding/applications/" + s.binding.application_ref + "/environments/"
            + s.binding.environment + "/artifacts/" + f.evidence.evidence_artifact.artifact_ref)
    client = TestClient(app)
    result = client.get(path)
    assert result.status_code == 200
    assert result.content == s.repository.get_artifact(SCOPE, f.evidence.evidence_artifact)
    assert "must-never-escape" not in result.text
    app.dependency_overrides[resolve_principal] = lambda: principal(("onboarding:read",))
    assert client.get(path).status_code == 403
    app.dependency_overrides[resolve_principal] = lambda: principal(
        ("onboarding:read", "onboarding:artifact:read"), scope="application-environment:other")
    assert client.get(path).status_code == 403
    assert_original_unchanged(s)


def test_occ_refresh_preserves_prior_artifacts_commands_and_backfills_missing_inventory():
    f = NativeOwnerFixture()
    s = f.scenario
    old = f.evidence
    old_bytes = s.repository.get_artifact(SCOPE, old.evidence_artifact)
    before_commands = {key: value for key, value in s.repository.records.items() if key[1] == "command"}
    # Simulate a deployed older publication that lacked both metadata records.
    del s.repository.records[(SCOPE, "artifact", old.evidence_artifact.artifact_ref)]
    del s.repository.records[(SCOPE, OWNER_GRANT_USE_KIND,
                              owner_grant_use_ref(f.policy.policy_ref, f.statement.owner_grant_ref))]
    updated = refresh(f, next_statement(f))
    assert updated.ref == old.ref and updated.revision == old.revision + 1
    assert updated.created_at == old.created_at and updated.updated_at > old.updated_at
    assert updated.statement_digest != old.statement_digest
    assert s.repository.get_artifact(SCOPE, old.evidence_artifact) == old_bytes
    for key, raw in before_commands.items():
        assert s.repository.records[key] == raw
    inventory = s.repository.get(SCOPE, "artifact", old.evidence_artifact.artifact_ref, ArtifactInventory)
    assert inventory.artifact == old.evidence_artifact
    assert inventory.required_read_actions == ("onboarding:artifact:read",)
    descriptor, data = s.service.artifact(s.binding, old.evidence_artifact.artifact_ref,
        principal(("onboarding:read", "onboarding:artifact:read")))
    assert descriptor == old.evidence_artifact and data == old_bytes
    assert_original_unchanged(s)


def test_expired_prior_grant_is_authenticated_at_previous_publication_time_without_renewal(monkeypatch):
    f = NativeOwnerFixture()
    at = f.statement.expires_at + timedelta(seconds=1)

    class ControlledDatetime:
        @staticmethod
        def now(zone):
            assert zone == UTC
            return at

    monkeypatch.setattr(owner_module, "datetime", ControlledDatetime)
    fresh = next_statement(f, not_before=at, expires_at=at + timedelta(minutes=2))
    old = f.evidence
    updated = refresh(f, fresh)
    assert updated.revision == 2
    # Original signed bytes still contain their original expired permission.
    _, _, prior = f.port._decoded_statement(f.scenario.binding, old.evidence_artifact)
    assert prior == f.statement and prior.expires_at < at
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", ["old-revision", "same-grant", "earlier-time", "expired-new"])
def test_refresh_denies_stale_occ_or_reused_or_noncurrent_grant(change):
    f = NativeOwnerFixture()
    before = dict(f.scenario.repository.records)
    statement = next_statement(f)
    revision = f.evidence.revision
    if change == "old-revision":
        revision += 1
    elif change == "same-grant":
        statement = next_statement(f, grant=f.statement.owner_grant_ref)
    elif change == "earlier-time":
        statement = next_statement(f, not_before=f.statement.not_before)
    else:
        statement = next_statement(f, not_before=datetime.now(UTC) - timedelta(minutes=2),
                                   expires_at=datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(HTTPException) as error:
        refresh(f, statement, revision=revision)
    assert error.value.status_code == 409 and f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_scoped_grant_index_denies_reissuing_an_older_grant_after_two_refreshes():
    f = NativeOwnerFixture()
    first = f.statement
    second = next_statement(f, "owner-grant:second")
    f.evidence = refresh(f, second, key="refresh-second")
    f.statement = second
    third = next_statement(f, "owner-grant:third")
    f.evidence = refresh(f, third, key="refresh-third")
    f.statement = third
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        refresh(f, next_statement(f, first.owner_grant_ref), key="reuse-first-later")
    assert error.value.status_code == 409 and f.scenario.repository.records == before


def test_refresh_replay_returns_prior_immutable_result_without_new_writes():
    f = NativeOwnerFixture()
    statement = next_statement(f)
    descriptor = f.artifact(statement)
    command = envelope(NativeCoordinationPublicationPayload, {
        "policy_ref": f.policy.policy_ref, "evidence_artifact": descriptor,
    }, subject=f.evidence.ref, revision=f.evidence.revision)
    result = f.port.publish(f.scenario.binding, f.scenario.user, "refresh-replay", command)
    before = dict(f.scenario.repository.records)
    assert f.port.publish(f.scenario.binding, f.scenario.user, "refresh-replay", command) == result
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["descriptor", "permissions", "scope"])
def test_existing_artifact_inventory_conflict_rolls_back_refresh(change):
    f = NativeOwnerFixture()
    statement = next_statement(f)
    descriptor = f.artifact(statement)
    from aigp_console_api.onboarding.service import header

    inventory = ArtifactInventory(
        **header(descriptor.artifact_ref, SCOPE, "actor:controlled"), artifact=descriptor)
    if change == "descriptor":
        inventory = inventory.model_copy(update={
            "artifact": descriptor.model_copy(update={"digest": content_digest("other")})})
    elif change == "permissions":
        inventory = inventory.model_copy(update={"required_read_actions": ("onboarding:read",)})
    else:
        inventory = inventory.model_copy(update={"scope_ref": "application-environment:other"})
    f.scenario.repository.records[(SCOPE, "artifact", descriptor.artifact_ref)] = canonical_bytes(inventory)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.port.publish(f.scenario.binding, f.scenario.user, "inventory-conflict",
            envelope(NativeCoordinationPublicationPayload, {
                "policy_ref": f.policy.policy_ref, "evidence_artifact": descriptor,
            }, subject=f.evidence.ref, revision=f.evidence.revision))
    assert error.value.status_code == 409 and f.scenario.repository.records == before


def test_inventory_cas_race_rolls_back_evidence_grant_and_command():
    f = NativeOwnerFixture()
    s = f.scenario
    statement = next_statement(f)
    descriptor = f.artifact(statement)
    from aigp_console_api.onboarding.service import header

    inventory = ArtifactInventory(
        **header(descriptor.artifact_ref, SCOPE, "actor:controlled"), artifact=descriptor)
    s.repository.insert(SCOPE, "artifact", inventory.ref, inventory)
    original = s.repository.transaction
    fired = False

    def transaction(actions):
        nonlocal fired
        if not fired and any(value.kind == OWNER_EVIDENCE_KIND for value in actions):
            fired = True
            original((Write(SCOPE, "artifact", inventory.ref,
                            changed(inventory, "actor:concurrent"), inventory.revision),))
        return original(actions)

    s.repository.transaction = transaction
    with pytest.raises(HTTPException):
        f.port.publish(s.binding, s.user, "inventory-race",
            envelope(NativeCoordinationPublicationPayload, {
                "policy_ref": f.policy.policy_ref, "evidence_artifact": descriptor,
            }, subject=f.evidence.ref, revision=f.evidence.revision))
    assert fired
    assert s.repository.get(SCOPE, OWNER_EVIDENCE_KIND, f.evidence.ref,
                            NativeCoordinationPublishedEvidence) == f.evidence
    assert s.repository.get(SCOPE, OWNER_GRANT_USE_KIND,
        owner_grant_use_ref(f.policy.policy_ref, statement.owner_grant_ref),
        owner_module.NativeCoordinationOwnerGrantUse) is None
    assert_original_unchanged(s)


def test_refresh_invalidates_prior_review_and_publication_subject_instead_of_renewing_it():
    f = NativeOwnerFixture()
    review = SimpleNamespace(legacy=f.legacy, owner_evidence=f.port.review(
        f.scenario.binding, f.legacy, f.policy.acceptance_binding))
    subject = next(value for value in review.owner_evidence.read_set
                   if value.subject_kind == OWNER_EVIDENCE_KIND)
    resolved = f.port.resolve_read_subject(f.scenario.binding, subject)
    assert resolved.revision == subject.logical_revision and resolved.digest == subject.digest
    authorization = SimpleNamespace(owner_grant=SimpleNamespace(
        evidence_artifact=f.evidence.evidence_artifact))
    checks = f.port.publication_checks(f.scenario.binding, review, authorization)
    assert len(checks) == 1 and checks[0].expected_revision == f.evidence.revision
    refresh(f, next_statement(f))
    updated = f.port.resolve_read_subject(f.scenario.binding, subject)
    assert updated.revision != subject.logical_revision
    with pytest.raises(ValueError):
        f.port.publication_checks(f.scenario.binding, review, authorization)
    with pytest.raises(HTTPException):
        f.scenario.repository.transaction(checks)
    assert_original_unchanged(f.scenario)


def counter_completion_fixture(monkeypatch):
    from apps.console.api.tests import test_native_budget_transition as budget_tests
    from aigp_console_api.onboarding.coordination_contracts import CoordinationDispatchReceipt
    from aigp_console_api.onboarding.service import header
    from aigp_console_api.onboarding_contracts import VerificationRecord

    monkeypatch.setattr(budget_tests, "NOW", datetime.now(UTC))
    initial, documents, after, _ = budget_tests.inputs()
    f = NativeOwnerFixture(counters=initial)
    s = f.scenario
    prior = s.service.read_set_resolver
    s.service.read_set_resolver = lambda binding, subject: (
        f.port.resolve_read_subject(binding, subject)
        if subject.subject_kind in {"approved-coordination-policy", OWNER_EVIDENCE_KIND}
        else prior(binding, subject))
    s.coordination.owner_port = f.port
    review = s.coordination.create_review(
        s.binding, s.user, "counter-owner-review", s.review_envelope(legacy_target_identity=GATEWAY))
    plan = s.ready_plan(review)
    authorization = s.authorize(plan, review)
    operation, effect, grant = s.new_execution(plan)
    baselines = f.port.capture_dispatch(s.binding, review, authorization, plan, operation, effect, grant)
    assert len(baselines) == 4
    observed = max(value.observed_at for value in baselines)
    complete_at = observed + timedelta(seconds=2)
    for value in documents[0]["budget_reservations"]:
        value["created_at"] = (observed + timedelta(milliseconds=1)).isoformat()
    for projection in after.values():
        projection["updated_at"] = {"S": (observed + timedelta(seconds=1)).isoformat()}
    artifact = store(s.repository, SCOPE, documents[0])
    record = VerificationRecord(
        **header("verification:controlled-native-counter", SCOPE, "service:controlled-verifier"),
        subject_ref=effect.target_binding_ref, subject_digest=effect.desired_postcondition_digest,
        check_id="counter-proof", check_version="1", source="approved-native",
        outcome="passed", observed_at=observed + timedelta(seconds=1),
        expires_at=complete_at + timedelta(minutes=1), evidence_artifact=artifact,
        coverage="Controlled exact SDK reservations and native counter read-back")
    verified = changed(effect, "service:controlled-worker", state="verified",
                       verification_refs=(record.ref,))
    values = dict(
        **header("coordination-dispatch:controlled", SCOPE, "service:controlled-worker"),
        operation_ref=operation.ref, plan_ref=plan.ref, plan_digest=plan.plan_digest,
        effect_ref=effect.ref, effect_id=effect.effect_id, target_epoch=effect.target_epoch,
        authorization_ref=authorization.ref, authorization_digest=authorization.authorization_digest,
        execution_grant_ref=grant.ref, source_digest=f.source_digest,
        configuration_digest=content_digest(f.approved), counter_baselines=baselines,
    )
    provisional = CoordinationDispatchReceipt(**values, receipt_digest="sha256:" + "0" * 64)
    receipt = CoordinationDispatchReceipt(**values, receipt_digest=content_digest(provisional.content()))
    for pin in f.port._counter_pins(f.policy):
        f.native.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))] = {
            "Item": after[pin.ref]}

    class ControlledDatetime:
        @staticmethod
        def now(zone):
            assert zone == UTC
            return complete_at

    monkeypatch.setattr(owner_module, "datetime", ControlledDatetime)
    return f, (s.binding, review, authorization, plan, operation, (verified,), grant, receipt, (record,))


def test_native_owner_complete_accepts_only_own_verified_sdk_delta_without_repricing_original(monkeypatch):
    f, arguments = counter_completion_fixture(monkeypatch)
    result = f.port.complete(*arguments)
    assert result.financial_obligations_preserved and result.owner_authority_current
    # Ordinary authorization stays strict: a changed aggregate is acceptable
    # only inside the receipt-backed, sealed-verification completion path.
    with pytest.raises(ValueError, match="fingerprint changed"):
        f.current()
    assert_original_unchanged(f.scenario)


def test_native_owner_baseline_and_publication_fence_commit_through_executor_intent(monkeypatch):
    from apps.console.api.tests import test_native_budget_transition as budget_tests
    from aigp_console_api.onboarding.coordination import DISPATCH_KIND
    from aigp_console_api.onboarding.executor import ExecutionContext, OnboardingExecutor

    monkeypatch.setattr(budget_tests, "NOW", datetime.now(UTC))
    f = NativeOwnerFixture(counters=budget_tests.inputs()[0])
    s = f.scenario
    prior = s.service.read_set_resolver
    s.service.read_set_resolver = lambda binding, subject: (
        f.port.resolve_read_subject(binding, subject)
        if subject.subject_kind in {"approved-coordination-policy", OWNER_EVIDENCE_KIND}
        else prior(binding, subject))
    s.coordination.owner_port = f.port
    review = s.coordination.create_review(
        s.binding, s.user, "native-intent-review", s.review_envelope(legacy_target_identity=GATEWAY))
    plan = s.ready_plan(review)
    s.authorize(plan, review)
    operation, effect, grant = s.new_execution(plan)
    executor = OnboardingExecutor(s.service)
    context = ExecutionContext(s.binding, plan, operation, effect, grant, None)
    registration = SimpleNamespace(coordination_guard=s.coordination)
    actions = executor._coordination_checks(context, registration, first_intent=True)
    receipts = tuple(value for value in actions if isinstance(value, Write))
    assert len(receipts) == 1 and receipts[0].kind == DISPATCH_KIND
    assert len(receipts[0].value.counter_baselines) == 4
    assert sum(value.kind == OWNER_EVIDENCE_KIND for value in actions) == 1
    s.repository.transaction((*actions, Write(SCOPE, "effect", effect.ref, effect)))
    assert s.repository.get(SCOPE, "effect", effect.ref, EffectRecord) == effect
    postclaim = executor._coordination_checks(context, registration)
    assert all(not isinstance(value, Write) for value in postclaim)
    s.repository.transaction(postclaim)
    assert_original_unchanged(s)


@pytest.mark.parametrize("failure", ["foreign-delta", "missing-baseline", "other-obligation",
                                    "foreign-verification", "missing-artifact", "unsealed-verification"])
def test_native_owner_completion_rejects_unrelated_or_unsealed_counter_changes(monkeypatch, failure):
    f, arguments = counter_completion_fixture(monkeypatch)
    values = list(arguments)
    if failure == "foreign-delta":
        pin = f.port._counter_pins(f.policy)[0]
        f.native.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))]["Item"]["spent"] = {"N": "0.9"}
    elif failure == "missing-baseline":
        values[7] = values[7].model_copy(update={"counter_baselines": values[7].counter_baselines[:-1]})
    elif failure == "other-obligation":
        f.native.views[TABLE]["Item"]["amount"] = {"N": "0"}
    elif failure == "foreign-verification":
        values[8] = (values[8][0].model_copy(update={"scope_ref": "application-environment:other"}),)
    elif failure == "missing-artifact":
        del f.scenario.repository.artifacts[(SCOPE, values[8][0].evidence_artifact.artifact_ref)]
    else:
        values[5] = (values[5][0].model_copy(update={"verification_refs": ()}),)
    with pytest.raises((ValueError, HTTPException)):
        f.port.complete(*values)
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("actions", [
    ("onboarding:read", "onboarding:plan", "onboarding:apply"),
    ("onboarding:read",), ("*",),
])
def test_owner_publication_requires_dedicated_finite_owner_action(actions):
    f = NativeOwnerFixture()
    before = dict(f.scenario.repository.records)
    command = envelope(NativeCoordinationPublicationPayload, {
        "policy_ref": f.policy.policy_ref, "evidence_artifact": f.evidence.evidence_artifact})
    with pytest.raises(HTTPException) as error:
        f.port.publish(f.scenario.binding, principal(actions), "wrong-role", command)
    assert error.value.status_code == 403
    assert f.scenario.repository.records == before
    assert AUTHORIZE_ACTION not in actions


def test_maintenance_status_race_rolls_back_immutable_owner_publication():
    f = NativeOwnerFixture()
    s = f.scenario
    # Controlled reset removes only the already published test evidence and
    # command. The original held/released receipt and old uncertainty remain.
    del s.repository.records[(SCOPE, OWNER_EVIDENCE_KIND, f.evidence.ref)]
    del s.repository.records[(SCOPE, OWNER_GRANT_USE_KIND,
                              owner_grant_use_ref(f.policy.policy_ref, f.statement.owner_grant_ref))]
    original = s.repository.transaction
    fired = False

    def transaction(actions):
        nonlocal fired
        if not fired and any(value.kind == OWNER_EVIDENCE_KIND for value in actions):
            fired = True
            status_ref = f.maintenance._status_ref(f.hold.ref)
            status = s.repository.get(SCOPE, STATUS_KIND, status_ref, MaintenanceHoldStatus)
            updated = changed(status, "actor:controlled", state="held", release_ref=None)
            original((Write(SCOPE, STATUS_KIND, status_ref, updated, status.revision),))
        return original(actions)

    s.repository.transaction = transaction
    artifact = f.artifact(f.statement)
    with pytest.raises(HTTPException) as error:
        f.port.publish(s.binding, s.user, "publication-race",
            envelope(NativeCoordinationPublicationPayload, {
                "policy_ref": f.policy.policy_ref, "evidence_artifact": artifact}))
    assert error.value.status_code == 409 and fired
    assert s.repository.get(SCOPE, OWNER_EVIDENCE_KIND, f.evidence.ref,
                            NativeCoordinationPublishedEvidence) is None
    assert_original_unchanged(s)


def test_new_maintenance_claim_during_native_reads_invalidates_owner_current_evidence():
    f = NativeOwnerFixture()
    s = f.scenario
    ref = f.hold.infrastructure_fence_ref
    fired = False

    def change_infra(_):
        nonlocal fired
        if not fired:
            fired = True
            fence = s.repository.get(TARGET_SCOPE, "target", ref, TargetFence)
            s.repository.replace(TARGET_SCOPE, "target", ref,
                changed(fence, "actor:controlled", epoch=fence.epoch + 1,
                        operation_ref="maintenance:new", effect_ref="maintenance-effect:new",
                        unresolved=True), fence.revision)

    f.native.after_read = change_infra
    with pytest.raises(HTTPException):
        f.current()
    assert fired
    assert_original_unchanged(s)


@pytest.mark.parametrize("change", [
    {"resource_arn": "arn:aws:lambda:us-west-2:123456789012:function:tool:2"},
    {"resource_arn": "arn:aws:lambda:us-west-2:123456789012:function:*"},
    {"kind": "gateway"},
    {"item_key": {"PK": "unexpected"}},
    {"client_id": "unexpected"},
])
def test_tool_pin_rejects_qualified_wildcard_wrong_kind_and_arbitrary_selectors(change):
    value = pins()[0].model_dump()
    value.update(change)
    with pytest.raises(ValidationError):
        NativeCoordinationReadPin.model_validate(value)


@pytest.mark.parametrize("change", [
    {"partition_key_name": "missing"},
    {"attribute_names": ("amount", "amount")},
    {"attribute_names": ("nested.payload",)},
    {"resource_arn": TABLE + "/index/all"},
    {"item_key": {"PK": "scope:\x00foreign"}},
])
def test_obligation_pin_requires_finite_exact_closed_key_projection(change):
    value = pins()[-1].model_dump()
    value.update(change)
    with pytest.raises(ValidationError):
        NativeCoordinationReadPin.model_validate(value)


@pytest.mark.parametrize("change", ["foreign-account", "foreign-region", "missing-read-permission",
                                    "foreign-leading-key", "application-publisher-key"])
def test_approved_authority_independently_fences_owner_key_and_native_reads(change):
    f = NativeOwnerFixture()
    value = f.approved.model_dump(mode="json")
    if change == "missing-read-permission":
        value["native_permissions"] = value["native_permissions"][:-1]
    elif change == "foreign-leading-key":
        value["native_permissions"][-1]["leading_keys"] = ["scope:foreign"]
    elif change == "application-publisher-key":
        value["coordination_policies"][0]["owner_signers"][0]["key_arn"] = (
            OWNER_KEY.replace(ACCOUNT, "999999999999"))
    else:
        old, new = (ACCOUNT, "999999999999") if change == "foreign-account" else (REGION, "eu-west-1")
        value["coordination_policies"][0]["read_pins"][0]["resource_arn"] = TOOL.replace(old, new)
    with pytest.raises(ValidationError):
        ApprovedApplicationAdapter.model_validate(value)


def test_optional_unselected_policy_preserves_historical_native_fixture_canonical_digest():
    _, _, _, composition, _, bindings, _, _, sources = native_fixture()
    for binding, (approved, _) in zip(bindings, sources, strict=True):
        historical = approved.model_dump(mode="json")
        assert "coordination_policies" not in historical
        original = canonical_bytes(historical)
        explicit_absent = ApprovedApplicationAdapter.model_validate({
            **historical, "coordination_policies": []})
        assert canonical_bytes(explicit_absent) == original
        assert content_digest(explicit_absent) == content_digest(approved)
        assert composition.entry(binding)["approved"] == explicit_absent


@pytest.mark.parametrize("hook", ["unapproved", "noncallable"])
def test_composed_host_refuses_optional_descriptor_hook_without_independent_policy(hook):
    service, _, _, composition, _, _, factory, _, sources = native_fixture(import_source=False)
    config = composition.configuration

    def loader(_):
        def adapter(configuration):
            hooks = factory(configuration)
            descriptor = hooks["effects"]["approved-native"]
            descriptor["coordination_binding_resolver"] = (
                lambda _: {"unapproved": True}) if hook == "unapproved" else None
            return hooks
        return adapter

    # A fresh service is required: this is initialization, not a registry override.
    fresh = native_fixture(import_source=False)
    with pytest.raises(ValueError, match="registration|approved owner policy"):
        ApprovedApplicationComposition(fresh[0], config, loader=loader, kms_clients={KEY_ARN: fresh[7]})
    assert not factory.starts
    assert all(not approved.coordination_policies for approved, _ in sources)


def test_composed_host_refuses_approved_policy_when_optional_descriptor_hook_is_missing():
    actual = native_fixture(import_source=False)
    _, _, _, composition, _, bindings, factory, kms, sources = actual
    scenario = Scenario()
    legacy = scenario.coordination._legacy(
        scenario.binding, scenario.old_operation.ref, scenario.old_effect.ref,
        scenario.acceptance.shared_resource_ref)
    policy = policy_for(bindings[0], legacy)
    approved = approved_with_policy(sources[0][0], policy)
    configuration = composition.configuration.model_copy(update={
        "application_adapters": (approved, sources[1][0])})
    fresh = native_fixture(import_source=False)
    with pytest.raises(ValueError, match="independent approved owner policy"):
        ApprovedApplicationComposition(fresh[0], configuration, loader=lambda _: factory,
                                       kms_clients={KEY_ARN: kms})
    assert not factory.starts
