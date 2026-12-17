"""Deployment-selected, signed ownership proof for additive coordination.

The source package declares an identity; this independent platform port decides
whether that identity may coexist with explicitly preserved legacy uncertainty.
No HTTP payload selects provider clients, resource keys, signers or projections.
"""

from __future__ import annotations

import base64
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.attestations import EnvelopeSignature, dsse_pae
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationCurrentState,
    CoordinationOwnerEvidence,
    CoordinationOwnerGrant,
)
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    ArtifactRef,
    EffectiveBindingSnapshot,
    ModelHeader,
    OnboardingPlan,
    ReadSetSubject,
    changed,
    content_digest,
)

Ref = Annotated[str, Field(min_length=1, max_length=512)]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
OWNER_PAYLOAD_TYPE = "application/vnd.aigp.coordination-owner+json"
OWNER_EVIDENCE_KIND = "coordination-owner-evidence"
OWNER_GRANT_USE_KIND = "coordination-owner-grant-use"


class ApprovedCoordinationOwnerSigner(ImmutableSchema):
    key_arn: str = Field(pattern=r"^arn:aws(?:-[^:]+)?:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+$")
    signer_ref: Ref
    signing_algorithm: Literal["ECDSA_SHA_256", "RSASSA_PSS_SHA_256", "RSASSA_PKCS1_V1_5_SHA_256"]


class NativeCoordinationReadPin(ImmutableSchema):
    """One closed, read-only native fingerprint selected by the platform owner."""

    ref: Ref
    kind: Literal["lambda", "gateway", "cognito-client", "dynamodb-item"]
    purpose: Literal[
        "tool-runtime", "workload-identity", "shared-route", "writer-exclusion",
        "legacy-financial-obligation",
    ]
    resource_arn: Ref
    client_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9]{1,128}$")] | None = None
    item_key: dict[str, str] = Field(default_factory=dict, max_length=2)
    partition_key_name: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")] | None = None
    attribute_names: tuple[str, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def closed_read(self):
        parts = self.resource_arn.split(":", 5)
        services = {"lambda": ("lambda", "function:"), "gateway": ("bedrock-agentcore", "gateway/"),
                    "cognito-client": ("cognito-idp", "userpool/"),
                    "dynamodb-item": ("dynamodb", "table/")}
        service, prefix = services[self.kind]
        if (len(parts) != 6 or parts[0] != "arn" or not parts[1].startswith("aws")
                or parts[2] != service or not parts[3] or not parts[4].isdigit()
                or len(parts[4]) != 12 or not parts[5].startswith(prefix)
                or any(char in self.resource_arn for char in "*?\n\r\x00")):
            raise ValueError("Coordination reads require exact native owner resources")
        if self.kind == "lambda" and parts[5].count(":") != 1:
            raise ValueError("Tool and writer fingerprints require an unqualified function ARN")
        if (self.kind == "cognito-client") != (self.client_id is not None):
            raise ValueError("Only a workload identity pin selects a Cognito client")
        if self.kind == "dynamodb-item":
            import re
            if (not self.item_key or not self.attribute_names
                    or self.partition_key_name not in self.item_key
                    or len(set(self.attribute_names)) != len(self.attribute_names)
                    or any(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) is None
                           for name in (*self.item_key, *self.attribute_names))
                    or any(not value or len(value) > 1024 or any(ord(c) < 32 for c in value)
                           for value in self.item_key.values())
                    or "/index/" in parts[5]):
                raise ValueError("Legacy obligations require exact keys and finite projected attributes")
        elif self.item_key or self.attribute_names or self.partition_key_name is not None:
            raise ValueError("Only obligation reads select item keys and attributes")
        allowed = {
            "tool-runtime": {"lambda"}, "workload-identity": {"cognito-client"},
            "shared-route": {"gateway"}, "writer-exclusion": {"lambda"},
            "legacy-financial-obligation": {"dynamodb-item"},
        }
        if self.kind not in allowed[self.purpose]:
            raise ValueError("Native pin differs from its ownership proof purpose")
        return self


class ApprovedCoordinationPolicy(ImmutableSchema):
    """A reviewed deployment artifact, independent of the application manifest."""

    policy_ref: Ref
    effect_kind: Ref
    acceptance_binding: CoordinationBinding
    owner_ref: Ref
    owner_evidence_ref: Ref
    owner_signers: tuple[ApprovedCoordinationOwnerSigner, ...] = Field(min_length=1, max_length=8)
    legacy_scope_ref: Ref
    legacy_operation_ref: Ref
    legacy_effect_ref: Ref
    legacy_snapshot_digest: Digest
    legacy_source_digest: Digest
    legacy_source_artifact: ArtifactRef
    legacy_payload_digest: Digest
    tool_operation: Ref
    read_pins: tuple[NativeCoordinationReadPin, ...] = Field(min_length=5, max_length=24)

    @model_validator(mode="after")
    def exact_policy(self):
        if self.acceptance_binding.domain != "application-acceptance":
            raise ValueError("Native partition policy requires a scoped acceptance binding")
        if len({pin.ref for pin in self.read_pins}) != len(self.read_pins):
            raise ValueError("Native coordination pins require unique references")
        if len({signer.key_arn for signer in self.owner_signers}) != len(self.owner_signers):
            raise ValueError("Owner signature authority requires unique exact keys")
        purposes = {pin.purpose for pin in self.read_pins}
        if purposes != {
            "tool-runtime", "workload-identity", "shared-route", "writer-exclusion",
            "legacy-financial-obligation",
        }:
            raise ValueError("Native partition proof requires all five ownership evidence classes")
        for purpose in ("tool-runtime", "workload-identity", "shared-route"):
            if sum(pin.purpose == purpose for pin in self.read_pins) != 1:
                raise ValueError("Physical identity, tool and shared route must be singular")
        return self


class NativeCoordinationOwnerStatement(ImmutableSchema):
    """Authenticated classification and exclusion delegation, never terminal proof."""

    schema_version: Literal[
        "aigp.coordination-owner-statement.v1", "aigp.coordination-owner-statement.v2"
    ]
    policy_digest: Digest
    legacy_source_digest: Digest
    legacy_source_artifact_digest: Digest
    legacy_payload_digest: Digest
    effect_class: Literal["bounded-read-only-application-acceptance"]
    original_outcome: Literal["unresolved"]
    obligations_inventory_digest: Digest
    maintenance_verification_ref: Ref
    maintenance_invariant_digest: Digest
    participating_writer_inventory_digest: Digest
    read_pins_digest: Digest
    native_read_digests: dict[Ref, Digest] = Field(min_length=5, max_length=24)
    owner_ref: Ref
    owner_grant_ref: Ref
    not_before: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def finite_delegation(self):
        # v1 is the explicitly retained historical 30-minute signed protocol.
        # v2 is the prospective 20-minute protocol; no signed bytes are rewritten.
        maximum = (1800 if self.schema_version == "aigp.coordination-owner-statement.v1"
                   else ORDINARY_WORKFLOW_WINDOW_SECONDS)
        if not 0 < (self.expires_at - self.not_before).total_seconds() <= maximum:
            raise ValueError("Native owner delegation exceeds its protocol window")
        return self


class NativeCoordinationOwnerEnvelope(ImmutableSchema):
    payloadType: Literal["application/vnd.aigp.coordination-owner+json"]
    payload: str = Field(min_length=1, max_length=512 * 1024)
    signatures: tuple[EnvelopeSignature, ...] = Field(min_length=1, max_length=8)


class NativeCoordinationPublishedEvidence(ModelHeader):
    policy_ref: Ref
    policy_digest: Digest
    evidence_artifact: ArtifactRef
    statement_digest: Digest


class NativeCoordinationPublicationPayload(ImmutableSchema):
    policy_ref: Ref
    evidence_artifact: ArtifactRef


class NativeCoordinationOwnerGrantUse(ModelHeader):
    policy_ref: Ref
    policy_digest: Digest
    owner_grant_ref: Ref
    statement_digest: Digest
    evidence_artifact: ArtifactRef


def owner_grant_use_ref(policy_ref, grant_ref):
    return "coordination-owner-grant-use:" + content_digest((policy_ref, grant_ref))[7:]


def coordination_policy_digest(policy):
    # The approved policy selects a stable scoped evidence record. Its envelope
    # can be published after native maintenance, avoiding a config/signature cycle.
    return content_digest(policy)


def native_read_projection(pin, result):
    """Finite views; raw client secrets or complete provider items never escape."""
    if pin.kind == "lambda":
        fields = ("FunctionArn", "CodeSha256", "Runtime", "Architectures", "State",
                  "LastUpdateStatus", "Timeout")
        view = {name: result.get(name) for name in fields}
        view["layer_arns"] = tuple(row.get("Arn") for row in result.get("Layers", ()))
        view["environment_digest"] = content_digest(result.get("Environment", {}).get("Variables", {}))
        return view
    if pin.kind == "gateway":
        return {name: result.get(name) for name in (
            "gatewayArn", "gatewayId", "status", "roleArn", "authorizerType",
            "authorizerConfiguration", "interceptorConfigurations", "policyEngineConfiguration",
            "protocolType", "protocolConfiguration",
        )}
    if pin.kind == "cognito-client":
        client = result.get("UserPoolClient", {})
        return {name: client.get(name) for name in (
            "UserPoolId", "ClientId", "AllowedOAuthFlows", "AllowedOAuthScopes",
            "AllowedOAuthFlowsUserPoolClient", "SupportedIdentityProviders", "ExplicitAuthFlows",
        )}
    item = result.get("Item")
    if not isinstance(item, dict) or not item:
        raise ValueError("Preserved financial obligation is unavailable")
    return {name: item.get(name) for name in pin.attribute_names}


class NativeCoordinationOwnerPort:
    """Current signature, source and independent native read-back for every gate."""

    def __init__(self, composition, *, clients=None):
        self.composition = composition
        self.clients = dict(clients or {})
        # Hosted API defaults to the fixed read-only verifier. Only a trusted
        # worker deployment opts into credential-bearing native reads. Injected
        # closed clients are the explicit controlled-test/native-owner seam.
        self.direct_client_reads = clients is not None or os.getenv(
            "AIGP_CONSOLE_COORDINATION_NATIVE_READ_MODE", "delegate") == "direct-native"

    def _client(self, service, region):
        key = (service, region)
        if key not in self.clients:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            self.clients[key] = boto3.client(
                service, region_name=region,
                config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1),
            )
        return self.clients[key]

    def _verifier_client(self, region):
        key = ("lambda-native-read", region)
        if key not in self.clients:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            self.clients[key] = boto3.client(
                "lambda", region_name=region,
                config=sdk_config(connect_timeout=2, read_timeout=20, total_max_attempts=1),
            )
        return self.clients[key]

    def _policy(self, binding, *, effect_kind=None, review=None, requested=None):
        entry = self.composition.entry(binding)
        policies = entry["approved"].coordination_policies
        matches = tuple(policy for policy in policies if (
            (effect_kind is None or policy.effect_kind == effect_kind)
            and (requested is None or policy.acceptance_binding == requested)
            and (review is None or (
                policy.acceptance_binding == review.owner_evidence.acceptance_binding
                and policy.legacy_snapshot_digest == review.legacy.digest
            ))
        ))
        if len(matches) != 1:
            raise ValueError("An exact deployment-approved partition policy is required")
        return entry, matches[0]

    def _read(self, pin, expected_digest, *, binding=None):
        arn = pin.resource_arn.split(":", 5)
        service, region, native_ref = arn[2], arn[3], arn[5]
        if pin.kind == "cognito-client" and not self.direct_client_reads:
            from aigp_console_api.providers.aws.coordination_read_verifier import (
                LambdaNativeReadDelegate,
            )
            if binding is None:
                raise ValueError("Exact application scope is required for delegated identity verification")
            approved = self.composition.entry(binding)["approved"]
            verifier = approved.coordination_read_verifier
            if verifier is None:
                raise ValueError("A fixed native identity read verifier is required")
            return LambdaNativeReadDelegate(
                verifier, self._verifier_client(verifier.function_arn.split(":")[3]),
            ).verify(binding.scope_ref, pin.ref, expected_digest, pin_digest=content_digest(pin))
        client = self._client("bedrock-agentcore-control" if pin.kind == "gateway" else service, region)
        if pin.kind == "lambda":
            result = client.get_function_configuration(FunctionName=pin.resource_arn)
            if (result.get("FunctionArn") != pin.resource_arn or result.get("State") != "Active"
                    or result.get("LastUpdateStatus") != "Successful"):
                raise ValueError("Pinned native writer/tool is not active and successful")
        elif pin.kind == "gateway":
            result = client.get_gateway(gatewayIdentifier=native_ref.removeprefix("gateway/"))
            if result.get("gatewayArn") != pin.resource_arn or result.get("status") != "READY":
                raise ValueError("Pinned shared route is unavailable")
        elif pin.kind == "cognito-client":
            result = client.describe_user_pool_client(
                UserPoolId=native_ref.removeprefix("userpool/"), ClientId=pin.client_id)
            row = result.get("UserPoolClient", {})
            if (row.get("UserPoolId") != native_ref.removeprefix("userpool/")
                    or row.get("ClientId") != pin.client_id):
                raise ValueError("Pinned machine identity is unavailable")
        else:
            names = {f"#p{index}": name for index, name in enumerate(pin.attribute_names)}
            result = client.get_item(
                TableName=pin.resource_arn, Key={name: {"S": value} for name, value in pin.item_key.items()},
                ConsistentRead=True, ProjectionExpression=",".join(names),
                ExpressionAttributeNames=names,
            )
        digest = content_digest(native_read_projection(pin, result))
        if digest != expected_digest:
            raise ValueError("Native coordination fingerprint changed")
        return digest

    def _current(self, binding, entry, policy, *, completing=False):
        approved = entry["approved"]
        # Current installed source authentication is separate from historical
        # source classification authenticated by the owner statement below.
        manifest = self.composition.manifest(binding, entry)
        evidence = self.composition.repository.get(
            binding.scope_ref, OWNER_EVIDENCE_KIND, policy.owner_evidence_ref,
            NativeCoordinationPublishedEvidence)
        if (evidence is None or evidence.scope_ref != binding.scope_ref
                or evidence.ref != policy.owner_evidence_ref or evidence.policy_ref != policy.policy_ref
                or evidence.policy_digest != coordination_policy_digest(policy)):
            raise ValueError("Published current owner evidence is unavailable")
        statement = self._verify_statement(binding, policy, evidence.evidence_artifact)
        if content_digest(statement) != evidence.statement_digest:
            raise ValueError("Published owner statement changed its immutable digest")
        self._verify_maintenance(binding, entry, policy, statement, manifest)
        pins = {pin.purpose: pin for pin in policy.read_pins}
        identity, tool, route = (pins[name] for name in (
            "workload-identity", "tool-runtime", "shared-route"))
        pool = identity.resource_arn.split(":", 5)[5].removeprefix("userpool/")
        region = identity.resource_arn.split(":")[3]
        issuer = f"https://cognito-idp.{region}.amazonaws.com/{pool}"
        expected_client = "workload-client:" + content_digest({
            "issuer": issuer, "client_id": identity.client_id}).removeprefix("sha256:")
        expected_tool = "tool-binding:" + content_digest({
            "tool_lambda_arn": tool.resource_arn, "raw_tool_operation": policy.tool_operation,
        }).removeprefix("sha256:")
        if (policy.acceptance_binding.workload_client_ref != expected_client
                or policy.acceptance_binding.tool_binding_ref != expected_tool
                or policy.acceptance_binding.shared_resource_ref != route.resource_arn):
            raise ValueError("Owner binding differs from actual physical client/tool/route pins")
        for pin in policy.read_pins:
            parts = pin.resource_arn.split(":")
            if parts[4] != approved.account_id or parts[3] != approved.region:
                raise ValueError("Native coordination pin escapes the approved account/Region")
            service = "bedrock-agentcore-control" if pin.kind == "gateway" else parts[2]
            self._client(service, parts[3])
        # These are independent read-only assertions. Bound concurrency and
        # construct clients first; never let a slow pin extend owner permission.
        from concurrent.futures import ThreadPoolExecutor
        counter_refs = {pin.ref for pin in self._counter_pins(policy)} if completing else set()
        with ThreadPoolExecutor(max_workers=4) as executor:
            tuple(executor.map(
                lambda pin: self._read(pin, statement.native_read_digests[pin.ref], binding=binding),
                tuple(pin for pin in policy.read_pins if pin.ref not in counter_refs),
            ))
        # A participating writer may claim maintenance during native reads.
        # Re-read the actual released hold, then the coordinator CAS-checks its
        # exact infrastructure revision with acceptance intent/send authority.
        self._verify_maintenance(binding, entry, policy, statement, manifest)
        now = datetime.now(UTC)
        if not statement.not_before <= now < statement.expires_at:
            raise ValueError("Native owner delegation expired during independent read-back")
        return statement, content_digest(manifest.source_binding), now, evidence

    @staticmethod
    def _counter_pins(policy):
        from aigp_console_api.onboarding.native_budget_transition import COUNTER_FIELDS

        return tuple(pin for pin in policy.read_pins
                     if (pin.kind == "dynamodb-item" and pin.purpose == "legacy-financial-obligation"
                         and set(pin.attribute_names) == COUNTER_FIELDS
                         and pin.partition_key_name == "pk" and set(pin.item_key) == {"pk", "sk"}))

    def _counter_projection(self, pin):
        names = {f"#p{index}": name for index, name in enumerate(pin.attribute_names)}
        response = self._client("dynamodb", pin.resource_arn.split(":")[3]).get_item(
            TableName=pin.resource_arn, Key={name: {"S": value} for name, value in pin.item_key.items()},
            ConsistentRead=True, ProjectionExpression=",".join(names), ExpressionAttributeNames=names)
        return native_read_projection(pin, response)

    def capture_dispatch(self, binding, review, authorization, plan, operation, effect, execution_grant):
        """Read-only SDK counter baselines, installed in the Core's intent CAS."""
        from aigp_console_api.onboarding.native_budget_transition import NativeBudgetCounterBaseline

        entry, policy = self._policy(binding, effect_kind=plan.effects[0].payload.kind, review=review)
        statement, _, _, evidence = self._current(binding, entry, policy)
        if (evidence.evidence_artifact != review.owner_evidence.evidence_artifact
                or evidence.evidence_artifact != authorization.owner_grant.evidence_artifact):
            raise ValueError("Dispatch baseline has different owner authority")
        baselines = []
        for pin in self._counter_pins(policy):
            projection = self._counter_projection(pin)
            digest = content_digest(projection)
            if digest != statement.native_read_digests[pin.ref]:
                raise ValueError("Native counter changed before the exact dispatch baseline")
            baselines.append(NativeBudgetCounterBaseline(
                pin_ref=pin.ref, table_arn=pin.resource_arn, key=pin.item_key,
                projection=projection, digest=digest, observed_at=datetime.now(UTC)))
        if not statement.not_before <= datetime.now(UTC) < statement.expires_at:
            raise ValueError("Owner grant expired during baseline capture")
        self.publication_checks(binding, review, authorization)
        return tuple(baselines)

    def complete(self, binding, review, authorization, plan, operation, verified_effects,
                 execution_grant, receipt, verification_records):
        """Fresh owner proof plus only this verified operation's exact SDK delta."""
        from aigp_console_api.onboarding.native_budget_transition import validate_budget_transition

        entry, policy = self._policy(binding, effect_kind=plan.effects[0].payload.kind, review=review)
        statement, source, _, evidence = self._current(binding, entry, policy, completing=True)
        if (evidence.evidence_artifact != review.owner_evidence.evidence_artifact
                or evidence.evidence_artifact != authorization.owner_grant.evidence_artifact):
            raise ValueError("Completion authority differs from its immutable dispatch")
        pins = self._counter_pins(policy)
        baselines = receipt.counter_baselines
        if {value.pin_ref for value in baselines} != {pin.ref for pin in pins}:
            raise ValueError("Completion omits or substitutes a signed native counter")
        for baseline in baselines:
            pin = next(pin for pin in pins if pin.ref == baseline.pin_ref)
            if (baseline.table_arn != pin.resource_arn or baseline.key != pin.item_key
                    or baseline.digest != statement.native_read_digests[pin.ref]):
                raise ValueError("Completion baseline differs from the exact approved native key")
        if pins:
            effects = {effect.target_binding_ref: effect for effect in verified_effects}
            documents = []
            now = datetime.now(UTC)
            for record in verification_records:
                effect = effects.get(record.subject_ref)
                if (effect is None or effect.scope_ref != binding.scope_ref
                        or record.scope_ref != binding.scope_ref or record.outcome != "passed"
                        or record.subject_digest != effect.desired_postcondition_digest
                        or record.ref not in effect.verification_refs
                        or not record.observed_at <= now < record.expires_at):
                    raise ValueError("Completion requires exact current-effect sealed verification")
                raw = self.composition.repository.get_artifact(binding.scope_ref, record.evidence_artifact)
                documents.append(parse_finite_json(raw, maximum_bytes=512 * 1024))
            projections = {pin.ref: self._counter_projection(pin) for pin in pins}
            validate_budget_transition(baselines, documents, projections,
                                       native_read_digests=statement.native_read_digests,
                                       now=datetime.now(UTC))
        self.publication_checks(binding, review, authorization)
        now = datetime.now(UTC)
        if not statement.not_before <= now < statement.expires_at:
            raise ValueError("Owner grant expired during exact completion read-back")
        return CoordinationCurrentState(
            scope_ref=binding.scope_ref, review_digest=review.review_digest,
            plan_digest=plan.plan_digest, owner_grant_ref=statement.owner_grant_ref,
            source_digest=source, current_configuration_digest=content_digest(entry["approved"]),
            owner_authority_current=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, financial_obligations_preserved=True,
            observed_at=now, expires_at=min(now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS), statement.expires_at))

    def _decoded_statement(self, binding, artifact):
        raw = self.composition.repository.get_artifact(binding.scope_ref, artifact)
        envelope = NativeCoordinationOwnerEnvelope.model_validate(
            parse_finite_json(raw, maximum_bytes=512 * 1024))
        payload = base64.b64decode(
            envelope.payload + "=" * (-len(envelope.payload) % 4), altchars=b"-_", validate=True)
        statement = NativeCoordinationOwnerStatement.model_validate(
            parse_finite_json(payload, maximum_bytes=256 * 1024))
        return envelope, payload, statement

    def _verify_statement(self, binding, policy, artifact, *, at=None):
        envelope, payload, statement = self._decoded_statement(binding, artifact)
        # Source publisher trust does not implicitly confer platform ownership.
        from aigp_console_api.providers.aws.approved_adapters import KmsSourceVerifier
        verifier = KmsSourceVerifier(policy.owner_signers, clients={
            signer.key_arn: self._client("kms", signer.key_arn.split(":")[3])
            for signer in policy.owner_signers
        })
        if len(payload) > 256 * 1024 or not verifier.verify(
            authenticated_bytes=dsse_pae(envelope.payloadType, payload), signatures=envelope.signatures,
        ):
            raise ValueError("Current trusted owner signature is unavailable")
        if (statement.policy_digest != coordination_policy_digest(policy)
                or statement.owner_ref != policy.owner_ref
                or statement.legacy_source_digest != policy.legacy_source_digest
                or statement.legacy_source_artifact_digest != policy.legacy_source_artifact.digest
                or statement.legacy_payload_digest != policy.legacy_payload_digest
                or statement.read_pins_digest != content_digest(policy.read_pins)
                or set(statement.native_read_digests) != {pin.ref for pin in policy.read_pins}
                or statement.obligations_inventory_digest != content_digest(tuple(
                    (pin, statement.native_read_digests.get(pin.ref))
                    for pin in policy.read_pins if pin.purpose == "legacy-financial-obligation"))):
            raise ValueError("Owner statement differs from the exact reviewed evidence")
        now = datetime.now(UTC) if at is None else at
        if not statement.not_before <= now < statement.expires_at:
            raise ValueError("Owner statement is expired or not current")
        return statement

    def _artifact_inventory_write(self, binding, principal, artifact):
        from aigp_console_api.onboarding.service import actor, header, invalid
        from aigp_console_api.onboarding_repository import Check, Write

        inventory = ArtifactInventory(
            **header(artifact.artifact_ref, binding.scope_ref, actor(principal)),
            artifact=artifact, required_read_actions=("onboarding:artifact:read",))
        previous = self.composition.repository.get(
            binding.scope_ref, "artifact", inventory.ref, ArtifactInventory)
        if previous is None:
            return Write(binding.scope_ref, "artifact", inventory.ref, inventory)
        if (previous.scope_ref != binding.scope_ref or previous.ref != inventory.ref
                or previous.artifact != artifact
                or previous.required_read_actions != inventory.required_read_actions):
            raise invalid("Independent owner artifact inventory conflicts.", status=409)
        return Check(binding.scope_ref, "artifact", previous.ref, previous.revision)

    def _grant_use_write(self, binding, principal, policy, statement, artifact, *, historical=False):
        from aigp_console_api.onboarding.service import actor, header, invalid
        from aigp_console_api.onboarding_repository import Check, Write

        record = NativeCoordinationOwnerGrantUse(
            **header(owner_grant_use_ref(policy.policy_ref, statement.owner_grant_ref),
                     binding.scope_ref, actor(principal)),
            policy_ref=policy.policy_ref, policy_digest=coordination_policy_digest(policy),
            owner_grant_ref=statement.owner_grant_ref, statement_digest=content_digest(statement),
            evidence_artifact=artifact)
        previous = self.composition.repository.get(
            binding.scope_ref, OWNER_GRANT_USE_KIND, record.ref, NativeCoordinationOwnerGrantUse)
        if previous is None:
            return Write(binding.scope_ref, OWNER_GRANT_USE_KIND, record.ref, record)
        fields = ("scope_ref", "ref", "policy_ref", "policy_digest", "owner_grant_ref",
                  "statement_digest", "evidence_artifact")
        if not historical or any(getattr(previous, field) != getattr(record, field) for field in fields):
            raise invalid("Owner grant was already used for an immutable proof.", status=409)
        return Check(binding.scope_ref, OWNER_GRANT_USE_KIND, previous.ref, previous.revision)

    def _verify_legacy_source(self, policy, legacy):
        repository = self.composition.repository
        old_plan = repository.get(
            legacy.legacy_scope_ref, "plan", legacy.plan_ref, OnboardingPlan)
        if (old_plan is None or old_plan.plan_digest != legacy.plan_digest
                or old_plan.plan_digest != content_digest(old_plan.content())):
            raise ValueError("Original source classification lacks its immutable plan")
        subject = old_plan.subject
        source = getattr(subject, "approved_source_binding", None)
        if source is not None:
            digest = content_digest(source)
        elif subject.kind == "effective-binding-snapshot":
            snapshot = repository.get(
                legacy.legacy_scope_ref, "snapshot", subject.snapshot_ref, EffectiveBindingSnapshot)
            if (snapshot is None or snapshot.snapshot_digest != subject.snapshot_digest
                    or snapshot.scope_ref != legacy.legacy_scope_ref):
                raise ValueError("Original source classification lacks its exact retained snapshot")
            # These are the original immutable source fields in the historical
            # snapshot contract; do not invent a source_binding field on Plan.
            digest = content_digest({
                "source_revision": snapshot.source_revision, "sdk_release_ref": snapshot.sdk_release_ref,
            })
            repository.get_artifact(legacy.legacy_scope_ref, snapshot.canonical_artifact)
        else:
            raise ValueError("Original effect does not have a supported source classification")
        if digest != policy.legacy_source_digest:
            raise ValueError("Owner classification differs from the original source identity")
        # The owner signed classification also binds the original archive bytes,
        # separate from the currently installed adapter and its source manifest.
        repository.get_artifact(legacy.legacy_scope_ref, policy.legacy_source_artifact)

    def _verify_maintenance(self, binding, entry, policy, statement, manifest):
        from aigp_console_api.onboarding.coordination_maintenance import (
            CoordinationMaintenanceService,
        )
        expected_configuration = content_digest(entry["approved"])
        configuration = getattr(self.composition, "configuration", None)
        continuations = tuple(
            value for value in getattr(configuration, "coordination_runtime_continuations", ())
            if (value.scope_ref, value.adapter_ref, value.policy_ref)
            == (binding.scope_ref, entry["approved"].adapter_ref, policy.policy_ref))
        if len(continuations) > 1:
            raise ValueError("Runtime maintenance continuation is not uniquely owned")
        if continuations:
            # Only a deployment-owned, whole predecessor→current mapping may
            # select the old receipt digest. It does not alter owner permission,
            # current reads, source/legacy checks, record revisions or CAS.
            expected_configuration = continuations[0].maintenance_configuration_digest(
                entry["approved"], policy.policy_ref)
        return CoordinationMaintenanceService(self.composition.coordination).verified_receipt(
            binding, statement.maintenance_verification_ref,
            expected_inventory_digest=statement.participating_writer_inventory_digest,
            expected_source_digest=content_digest(manifest.source_binding),
            expected_configuration_digest=expected_configuration,
            expected_invariant_digest=statement.maintenance_invariant_digest,
            expected_legacy_snapshot_digest=policy.legacy_snapshot_digest,
            expected_infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure",
                security_domain_ref=binding.security_domain_ref,
                shared_resource_ref=policy.acceptance_binding.shared_resource_ref),
        )

    def _require_maintenance_reads(self, binding, principal, statement):
        """Authorize the exact preserved scopes before loading their records."""
        from aigp_console_api.onboarding.coordination_contracts import CoordinationReview
        from aigp_console_api.onboarding.coordination_maintenance import (
            HOLD_KIND,
            RELEASE_KIND,
            MaintenanceHold,
            MaintenanceRelease,
        )
        from aigp_console_api.onboarding.maintenance_review_contracts import MaintenanceReview
        coordination = self.composition.coordination
        release = coordination._record(
            binding.scope_ref, RELEASE_KIND, statement.maintenance_verification_ref, MaintenanceRelease)
        hold = coordination._record(binding.scope_ref, HOLD_KIND, release.hold_ref, MaintenanceHold)
        models = {"coordination-review": CoordinationReview, "coordination-maintenance-review": MaintenanceReview}
        if hold.review_kind not in models:
            raise ValueError("Maintenance uses an unavailable review namespace")
        # Only the authorized new-scope metadata is loaded here. The full
        # receipt validator reads preserved source artifacts and records later.
        review = coordination._record(
            binding.scope_ref, hold.review_kind, hold.review_ref, models[hold.review_kind])
        principal.require("onboarding:read", review.legacy.legacy_scope_ref)
        for participant in getattr(review.owner_evidence, "protected_participants", ()):
            principal.require("onboarding:read", participant.legacy.legacy_scope_ref)

    def _maintenance_checks(self, binding, release, fence):
        from aigp_console_api.onboarding.coordination import TARGET_SCOPE
        from aigp_console_api.onboarding.coordination_maintenance import (
            HOLD_KIND,
            RELEASE_KIND,
            STATUS_KIND,
            CoordinationMaintenanceService,
            MaintenanceHold,
            MaintenanceHoldStatus,
        )
        from aigp_console_api.onboarding_repository import Check
        coordination = self.composition.coordination
        hold = coordination._record(binding.scope_ref, HOLD_KIND, release.hold_ref, MaintenanceHold)
        status = coordination._record(
            binding.scope_ref, STATUS_KIND, CoordinationMaintenanceService._status_ref(hold.ref),
            MaintenanceHoldStatus)
        if status.state != "released" or status.release_ref != release.ref:
            raise ValueError("Maintenance ownership changed during publication")
        maintenance = CoordinationMaintenanceService(coordination)
        review = maintenance._review(
            binding, hold.review_ref, hold.review_kind)
        preservation = getattr(maintenance, "preservation_checks", None)
        if preservation is None:
            if getattr(review.owner_evidence, "protected_participants", ()):
                raise ValueError("Protected maintenance requires its exact preservation checks")
            preserved = coordination._preservation_checks(binding, review)
        else:
            preserved = preservation(binding, review)
        return (
            *preserved,
            Check(binding.scope_ref, HOLD_KIND, hold.ref, hold.revision),
            Check(binding.scope_ref, STATUS_KIND, status.ref, status.revision),
            Check(binding.scope_ref, RELEASE_KIND, release.ref, release.revision),
            Check(TARGET_SCOPE, "target", fence.ref, fence.revision),
        )

    def publish(self, binding, principal, key, envelope):
        from aigp_console_api.onboarding.coordination import AUTHORIZE_ACTION
        from aigp_console_api.onboarding.service import actor, header, invalid
        from aigp_console_api.onboarding_repository import Write
        service = self.composition.service
        principal.require(AUTHORIZE_ACTION, binding.scope_ref)
        if AUTHORIZE_ACTION not in principal.actions:
            raise invalid("Publishing owner proof requires the finite owner action.", status=403)
        self.composition.coordination._scope(binding, principal, action=AUTHORIZE_ACTION)
        entry = self.composition.entry(binding)
        policy = next((p for p in entry["approved"].coordination_policies
                       if p.policy_ref == envelope.payload.policy_ref), None)
        if policy is None:
            raise invalid("An exact approved owner policy is required.", status=409)
        # Publishing a signed packet is still a human read boundary. Authority
        # over a new application does not disclose another application's hold.
        principal.require("onboarding:read", policy.legacy_scope_ref)
        previous, _, _ = service._existing(
            binding.scope_ref, "onboarding:coordination:publish-owner", principal, key, envelope)
        if previous:
            return service.replay_result(previous, NativeCoordinationPublishedEvidence)
        old_evidence = None
        if envelope.expected_revision == 0:
            service._create(envelope)
        else:
            old_evidence = self.composition.repository.get(
                binding.scope_ref, OWNER_EVIDENCE_KIND, policy.owner_evidence_ref,
                NativeCoordinationPublishedEvidence)
            if old_evidence is None:
                raise invalid("Current owner evidence is unavailable for refresh.", status=409)
            service._expected(envelope, old_evidence)
            if (old_evidence.scope_ref != binding.scope_ref
                    or old_evidence.ref != policy.owner_evidence_ref
                    or old_evidence.policy_ref != policy.policy_ref
                    or old_evidence.policy_digest != coordination_policy_digest(policy)):
                raise invalid("Current owner evidence differs from the exact policy.", status=409)
        try:
            manifest = self.composition.manifest(binding, entry)
            statement = self._verify_statement(binding, policy, envelope.payload.evidence_artifact)
            if statement.schema_version != "aigp.coordination-owner-statement.v2":
                raise ValueError("New owner publication requires the twenty-minute v2 protocol")
            self._require_maintenance_reads(binding, principal, statement)
            release, fence = self._verify_maintenance(binding, entry, policy, statement, manifest)
            checks = self._maintenance_checks(binding, release, fence)
            historical = ()
            if old_evidence is not None:
                # Historical receipt is not fresh authority. Authenticate its
                # immutable bytes/digest, never extend its expired grant.
                old_statement = self._verify_statement(
                    binding, policy, old_evidence.evidence_artifact, at=old_evidence.updated_at)
                if (content_digest(old_statement) != old_evidence.statement_digest
                        or old_statement.policy_digest != old_evidence.policy_digest
                        or statement.owner_grant_ref == old_statement.owner_grant_ref
                        or statement.not_before <= old_statement.not_before):
                    raise ValueError("Refresh requires a distinct, strictly later owner grant")
                historical = (
                    self._artifact_inventory_write(binding, principal, old_evidence.evidence_artifact),
                    self._grant_use_write(binding, principal, policy, old_statement,
                                          old_evidence.evidence_artifact, historical=True),
                )
        except Exception:
            raise invalid("Current independent owner proof is unavailable.", status=409) from None
        evidence = (NativeCoordinationPublishedEvidence(
            **header(policy.owner_evidence_ref, binding.scope_ref, actor(principal)),
            policy_ref=policy.policy_ref, policy_digest=coordination_policy_digest(policy),
            evidence_artifact=envelope.payload.evidence_artifact, statement_digest=content_digest(statement),
        ) if old_evidence is None else changed(
            old_evidence, actor(principal), evidence_artifact=envelope.payload.evidence_artifact,
            statement_digest=content_digest(statement)))
        # Normal artifact reads use this scoped inventory, independent of the
        # storage read that authenticated the signature. Register both records
        # atomically; an existing immutable inventory may only be reused exactly.
        inventory_write = self._artifact_inventory_write(binding, principal, envelope.payload.evidence_artifact)
        grant_write = self._grant_use_write(
            binding, principal, policy, statement, envelope.payload.evidence_artifact)
        if not statement.not_before <= datetime.now(UTC) < statement.expires_at:
            raise invalid("Owner permission expired during proof publication.", status=409)
        return service._commit(
            binding.scope_ref, "onboarding:coordination:publish-owner", principal, key, envelope,
            (*checks, *historical, inventory_write, grant_write,
             Write(binding.scope_ref, OWNER_EVIDENCE_KIND, evidence.ref, evidence,
                   None if old_evidence is None else old_evidence.revision)),
            OWNER_EVIDENCE_KIND, evidence,
        )

    def review(self, binding, legacy, requested):
        entry, policy = self._policy(binding, requested=requested)
        if (policy.acceptance_binding != requested or policy.legacy_scope_ref != legacy.legacy_scope_ref
                or policy.legacy_operation_ref != legacy.operation_ref
                or policy.legacy_effect_ref != legacy.effect_ref
                or policy.legacy_snapshot_digest != legacy.digest
                or policy.legacy_payload_digest != legacy.payload_artifact.digest
                or policy.acceptance_binding.security_domain_ref != binding.security_domain_ref):
            raise ValueError("Owner policy does not cover this original immutable attempt")
        self._verify_legacy_source(policy, legacy)
        statement, source_digest, now, evidence = self._current(binding, entry, policy)
        return CoordinationOwnerEvidence(
            scope_ref=binding.scope_ref, legacy_snapshot_digest=legacy.digest,
            acceptance_binding=policy.acceptance_binding,
            infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure", security_domain_ref=binding.security_domain_ref,
                shared_resource_ref=requested.shared_resource_ref),
            effect_class="application-acceptance", classification_verified=True,
            old_dispatch_excluded=True, participating_writers_excluded=True,
            legacy_records_preserved=True, financial_obligations_preserved=True,
            original_outcome="unresolved", source_authority_ref=entry["approved"].source.source_inventory_ref,
            source_digest=source_digest, current_configuration_digest=content_digest(entry["approved"]),
            obligations_inventory_digest=statement.obligations_inventory_digest,
            owner_ref=policy.owner_ref, evidence_artifact=evidence.evidence_artifact,
            read_set=(ReadSetSubject(
                subject_ref=policy.policy_ref, subject_kind="approved-coordination-policy",
                logical_revision=1, digest=content_digest(policy), observed_at=now,
                invalidation_rule_ref="rule:exact-approved-coordination-policy"), ReadSetSubject(
                subject_ref=evidence.ref, subject_kind=OWNER_EVIDENCE_KIND,
                logical_revision=evidence.revision, digest=content_digest(evidence), observed_at=now,
                invalidation_rule_ref="rule:exact-current-owner-evidence")),
            observed_at=now, expires_at=min(now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS), statement.expires_at),
            maintenance_verification_ref=statement.maintenance_verification_ref,
        )

    def authorize(self, binding, review, plan, effect, principal):
        entry, policy = self._policy(binding, effect_kind=effect.payload.kind, review=review)
        statement, source_digest, now, evidence = self._current(binding, entry, policy)
        if evidence.evidence_artifact != review.owner_evidence.evidence_artifact:
            raise ValueError("Owner evidence changed since its immutable review")
        return CoordinationOwnerGrant(
            scope_ref=binding.scope_ref, review_digest=review.review_digest,
            plan_ref=plan.ref, plan_digest=plan.plan_digest, effect_id=effect.effect_id,
            owner_grant_ref=statement.owner_grant_ref, owner_ref=policy.owner_ref,
            source_digest=source_digest, current_configuration_digest=content_digest(entry["approved"]),
            evidence_artifact=evidence.evidence_artifact, not_before=now,
            expires_at=min(now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS),
                           plan.expires_at, review.owner_evidence.expires_at, statement.expires_at),
        )

    def current(self, binding, review, authorization, plan):
        entry, policy = self._policy(binding, review=review)
        statement, source_digest, now, evidence = self._current(binding, entry, policy)
        if (evidence.evidence_artifact != review.owner_evidence.evidence_artifact
                or evidence.evidence_artifact != authorization.owner_grant.evidence_artifact):
            raise ValueError("Current owner evidence differs from reviewed execution authority")
        return CoordinationCurrentState(
            scope_ref=binding.scope_ref, review_digest=review.review_digest,
            plan_digest=plan.plan_digest, owner_grant_ref=statement.owner_grant_ref,
            source_digest=source_digest, current_configuration_digest=content_digest(entry["approved"]),
            owner_authority_current=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, financial_obligations_preserved=True,
            observed_at=now, expires_at=min(now + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS), statement.expires_at),
        )

    def resolve_read_subject(self, binding, subject):
        entry = self.composition.entry(binding)
        if subject.subject_kind == OWNER_EVIDENCE_KIND:
            policies = tuple(policy for policy in entry["approved"].coordination_policies
                             if policy.owner_evidence_ref == subject.subject_ref)
            if len(policies) != 1:
                return None
            policy = policies[0]
            record = self.composition.repository.get(
                binding.scope_ref, OWNER_EVIDENCE_KIND, policy.owner_evidence_ref,
                NativeCoordinationPublishedEvidence)
            if (record is None or record.scope_ref != binding.scope_ref
                    or record.ref != policy.owner_evidence_ref or record.policy_ref != policy.policy_ref
                    or record.policy_digest != coordination_policy_digest(policy)):
                return None
            return SimpleNamespace(revision=record.revision, digest=content_digest(record))
        policy = next((policy for policy in entry["approved"].coordination_policies
                       if policy.policy_ref == subject.subject_ref), None)
        if subject.subject_kind != "approved-coordination-policy" or policy is None:
            return None
        return SimpleNamespace(revision=1, digest=content_digest(policy))

    def publication_checks(self, binding, review, authorization):
        """Current publication is fenced in the same intent/finalization CAS."""
        from aigp_console_api.onboarding_repository import Check

        _, policy = self._policy(binding, review=review)
        record = self.composition.repository.get(
            binding.scope_ref, OWNER_EVIDENCE_KIND, policy.owner_evidence_ref,
            NativeCoordinationPublishedEvidence)
        if (record is None or record.scope_ref != binding.scope_ref
                or record.policy_ref != policy.policy_ref
                or record.policy_digest != coordination_policy_digest(policy)
                or record.evidence_artifact != review.owner_evidence.evidence_artifact
                or record.evidence_artifact != authorization.owner_grant.evidence_artifact):
            raise ValueError("Current owner publication differs from reviewed authority")
        subjects = tuple(subject for subject in review.owner_evidence.read_set
                         if subject.subject_kind == OWNER_EVIDENCE_KIND)
        if subjects and (len(subjects) != 1
                or (subjects[0].subject_ref, subjects[0].logical_revision, subjects[0].digest)
                != (record.ref, record.revision, content_digest(record))):
            raise ValueError("Immutable owner publication subject changed")
        return (Check(binding.scope_ref, OWNER_EVIDENCE_KIND, record.ref, record.revision),)

    def nonacceptance_checks(self, binding, plan, operation, effect, grant, proof):
        from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
            NativeNonAcceptanceOwner,
        )
        return NativeNonAcceptanceOwner(self).checks(binding, plan, operation, effect, grant, proof)

    def publish_nonacceptance(self, binding, principal, key, envelope):
        from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
            NativeNonAcceptanceOwner,
        )
        return NativeNonAcceptanceOwner(self).publish(binding, principal, key, envelope)

    def revoke_nonacceptance(self, binding, principal, ref, key, envelope):
        from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
            NativeNonAcceptanceOwner,
        )
        return NativeNonAcceptanceOwner(self).revoke(binding, principal, ref, key, envelope)

    def selected_nonacceptance(self, context):
        from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
            NativeNonAcceptanceOwner,
        )
        return NativeNonAcceptanceOwner(self).selected(context)

    def read_back_nonacceptance(self, context):
        from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
            NativeNonAcceptanceOwner,
        )
        return NativeNonAcceptanceOwner(self).read_back(context)
