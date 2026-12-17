"""Pinned installed adapter authority and source signature verification.

Only an immutable reviewed deployment artifact chooses executable adapters.
Browser payloads never choose imports, filesystem paths, credentials or clients.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import importlib.metadata
import importlib.util
import sys
from importlib.machinery import PathFinder
from pathlib import Path
from typing import Annotated

from pydantic import Field, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.attestations import SourceModelExpectations
from aigp_console_api.onboarding.canonical import canonical_bytes, content_digest
from aigp_console_api.onboarding.configuration_models import OwnerRuleSet
from aigp_console_api.onboarding.contract_config_routes import ParentProfileProjection
from aigp_console_api.onboarding_contracts import ArtifactRef
from aigp_console_api.providers.aws.coordination_maintenance_owner import (
    ApprovedMaintenanceContinuationPolicy,
    ApprovedNativeMaintenancePolicy,
)
from aigp_console_api.providers.aws.coordination_owner import ApprovedCoordinationPolicy
from aigp_console_api.providers.aws.coordination_read_verifier import NativeReadVerifierBinding
from aigp_console_api.providers.aws.native_permissions import NativePermission

Ref = Annotated[str, Field(min_length=1, max_length=512)]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
RESERVED_ROOTS = frozenset({"aigp_console_api", "agentic_harness", "agentic_harness_delivery",
                           "agentic_harness_testing", "boto3", "botocore", "fastapi", "pydantic"})
MAX_INSTALLED_FILES = 4096
MAX_INSTALLED_BYTES = 64 * 1024 * 1024
_VERIFIED_IMPORTS = {}


class ApprovedInstallation(ImmutableSchema):
    distribution: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    version: str = Field(min_length=1, max_length=128)
    tree_digest: Digest
    factory: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*$")
    package_artifact_digest: Digest

    @model_validator(mode="after")
    def consumer_owned(self):
        root = self.factory.partition(":")[0].partition(".")[0]
        normalized = self.distribution.lower().replace("_", "-").replace(".", "-")
        if root in RESERVED_ROOTS or root in sys.stdlib_module_names or normalized in {
            "aigp-agentic-harness", "aigp-agentic-harness-delivery", "aigp-agentic-harness-testing",
            "aigp-console-api", "boto3", "botocore", "fastapi", "pydantic",
        }:
            raise ValueError("Consumer adapters cannot replace platform, provider, or standard-library owners")
        return self


class ApprovedSourceSigner(ImmutableSchema):
    key_arn: str = Field(pattern=r"^arn:aws(?:-[^:]+)?:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+$")
    signer_ref: Ref
    builder_ref: Ref
    signing_algorithm: str = Field(pattern=r"^(ECDSA_SHA_256|RSASSA_PSS_SHA_256|RSASSA_PKCS1_V1_5_SHA_256)$")


class ApprovedSourcePolicy(ImmutableSchema):
    artifact_name: Ref
    signers: tuple[ApprovedSourceSigner, ...] = Field(min_length=1, max_length=8)
    build_type: Ref
    external_parameters: dict
    repository_uri: str = Field(min_length=1, max_length=2048)
    source_subject_ref: Ref
    source_inventory_ref: Ref
    schema_manifest: ArtifactRef
    source_model_attestation: ArtifactRef

    @model_validator(mode="after")
    def unique_signer_pairs(self):
        if len({(s.key_arn, s.signer_ref, s.builder_ref) for s in self.signers}) != len(self.signers):
            raise ValueError("Approved source signer pairs must be unique")
        canonical_bytes(self.external_parameters)
        return self


class ApprovedApplicationAdapter(ImmutableSchema):
    adapter_ref: Ref
    application_ref: Ref
    environment: str = Field(pattern=r"^environment:", max_length=512)
    scope_ref: Ref
    target_binding_ref: Ref
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(pattern=r"^[a-z0-9-]{3,32}$")
    installation: ApprovedInstallation
    source: ApprovedSourcePolicy
    allowed_actions: tuple[Ref, ...] = Field(min_length=1, max_length=64)
    allowed_owners: tuple[Ref, ...] = Field(min_length=1, max_length=29)
    allowed_purposes: tuple[str, ...] = Field(min_length=1, max_length=7)
    allowed_target_identities: tuple[Ref, ...] = Field(min_length=1, max_length=64)
    configuration: dict
    parent_profiles: tuple[ParentProfileProjection, ...] = Field(min_length=1, max_length=29)
    rule_sets: tuple[OwnerRuleSet, ...] = Field(min_length=1, max_length=29)
    parent_read_set_refs: tuple[Ref, ...] = Field(min_length=1, max_length=64)
    configuration_digest: Digest
    native_permissions: tuple[NativePermission, ...] = Field(default=(), max_length=32)
    coordination_policies: tuple[ApprovedCoordinationPolicy, ...] = Field(default=(), max_length=16)
    maintenance_policies: tuple[ApprovedNativeMaintenancePolicy, ...] = Field(default=(), max_length=16)
    maintenance_continuation_policies: tuple[ApprovedMaintenanceContinuationPolicy, ...] = Field(
        default=(), max_length=16)
    coordination_read_verifier: NativeReadVerifierBinding | None = None

    @model_serializer(mode="wrap")
    def historical_authority(self, serializer):
        values = serializer(self)
        # This field did not exist in historical approved source receipts. An
        # unselected additive seam must not change their canonical plan hashes.
        if not self.coordination_policies:
            values.pop("coordination_policies", None)
        if not self.maintenance_policies:
            values.pop("maintenance_policies", None)
        if not self.maintenance_continuation_policies:
            values.pop("maintenance_continuation_policies", None)
        if self.coordination_read_verifier is None:
            values.pop("coordination_read_verifier", None)
        return values

    @model_validator(mode="after")
    def bounded_authority(self):
        for values in (self.allowed_actions, self.allowed_owners, self.allowed_purposes,
                       self.allowed_target_identities, self.parent_read_set_refs):
            if len(values) != len(set(values)):
                raise ValueError("Approved adapter authority must not duplicate references")
        if set(self.allowed_purposes) - {
            "bootstrap", "contract_publication", "registration", "activation",
            "compensation", "retirement", "runtime_routing",
        }:
            raise ValueError("Adapter purpose is outside the fixed lifecycle protocol")
        if len({p.owner for p in self.parent_profiles}) != len(self.parent_profiles) or len({
            r.capability for r in self.rule_sets
        }) != len(self.rule_sets):
            raise ValueError("Approved compiler baselines and rules must have unique owners")
        if len({p.permission_ref for p in self.native_permissions}) != len(self.native_permissions):
            raise ValueError("Native permission references must be unique")
        if (len({policy.policy_ref for policy in self.coordination_policies})
                != len(self.coordination_policies)
                or len({policy.effect_kind for policy in self.coordination_policies})
                != len(self.coordination_policies)):
            raise ValueError("Approved coordination policies require unique references and effect kinds")
        if len({policy.policy_ref for policy in self.maintenance_policies}) != len(self.maintenance_policies):
            raise ValueError("Maintenance policies require unique exact references")
        for policy in self.maintenance_policies:
            if policy.infrastructure_binding.shared_resource_ref not in self.allowed_target_identities:
                raise ValueError("Maintenance infrastructure lacks exact independently approved ownership")
        continuations = self.maintenance_continuation_policies
        if (
            len({policy.policy_ref for policy in continuations}) != len(continuations)
            or len({policy.hold_ref for policy in continuations}) != len(continuations)
        ):
            raise ValueError("Continuation approval must have unique exact policies and holds")
        for continuation in continuations:
            parents = tuple(policy for policy in self.maintenance_policies
                            if policy.policy_ref == continuation.maintenance_policy_ref)
            if len(parents) != 1 or content_digest(parents[0]) != continuation.maintenance_policy_digest:
                raise ValueError("Continuation approval requires its exact original maintenance policy")
        if (self.coordination_read_verifier is not None
                and self.coordination_read_verifier.function_arn.split(":")[3:5]
                != [self.region, self.account_id]):
            raise ValueError("Native read verifier escapes the approved account and Region")
        for policy in self.coordination_policies:
            binding = policy.acceptance_binding
            if ((binding.application_ref, binding.environment, binding.scope_ref)
                    != (self.application_ref, self.environment, self.scope_ref)
                    or binding.identity not in self.allowed_target_identities):
                raise ValueError("Coordination policy differs from exact approved application authority")
        for policy in (*self.coordination_policies, *self.maintenance_policies):
            actions = {"lambda": "lambda:GetFunctionConfiguration",
                       "gateway": "bedrock-agentcore:GetGateway",
                       "cognito-client": "cognito-idp:DescribeUserPoolClient",
                       "dynamodb-item": "dynamodb:GetItem"}
            for pin in policy.read_pins:
                permissions = tuple(permission for permission in self.native_permissions
                                    if actions[pin.kind] in permission.actions
                                    and pin.resource_arn in permission.resource_arns)
                if not permissions:
                    raise ValueError("Owner read pin lacks exact independently reviewed native authority")
                if pin.kind == "dynamodb-item" and not any(
                    permission.dynamodb_isolation == "dedicated-table"
                    or pin.item_key[pin.partition_key_name] in permission.leading_keys
                    or any(pin.item_key[pin.partition_key_name].startswith(prefix)
                           for prefix in permission.leading_key_prefixes)
                    for permission in permissions
                ):
                    raise ValueError("Owner obligation key escapes its reviewed native partition")
            for signer in policy.owner_signers:
                if signer.key_arn.split(":")[3:5] != [self.region, self.account_id]:
                    raise ValueError("Coordination owner signer escapes the approved account/Region")
        for permission in self.native_permissions:
            for arn in permission.resource_arns:
                parts = arn.split(":", 5)
                if parts[4] != self.account_id or parts[3] != ("" if parts[2] == "iam" else self.region):
                    raise ValueError("Native permission target differs from approved account and Region")
        if self.configuration_digest != content_digest(self.configuration):
            raise ValueError("Approved adapter configuration differs from its content digest")
        if len(canonical_bytes(self.configuration)) > 256 * 1024:
            raise ValueError("Approved adapter configuration exceeds its bounded size")
        return self


def installed_tree(distribution):
    """Hash installed RECORD-owned bytes; exclude installation-generated metadata."""

    dist = importlib.metadata.distribution(distribution)
    files = dist.files
    if files is None or not 0 < len(files) <= MAX_INSTALLED_FILES:
        raise RuntimeError("Approved adapter distribution has no bounded installed file inventory")
    root = Path(dist.locate_file("")).resolve()
    entries, owned, total = [], set(), 0
    for name in files:
        relative = str(name).replace("\\", "/")
        # Pip generates these after installing the already-reviewed wheel.
        if (relative.endswith(".pyc") or "/__pycache__/" in relative
                or relative.endswith((".dist-info/RECORD", ".dist-info/INSTALLER",
                                      ".dist-info/REQUESTED", ".dist-info/direct_url.json"))):
            continue
        declared = Path(dist.locate_file(name))
        path = declared.resolve()
        if not path.is_relative_to(root) or not path.is_file() or declared.is_symlink():
            raise RuntimeError("Approved adapter file inventory escapes its installed root")
        size = path.stat().st_size
        total += size
        if total > MAX_INSTALLED_BYTES:
            raise RuntimeError("Approved adapter installed file inventory exceeds its byte bound")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append((relative, size, digest))
        owned.add(path)
    if not entries:
        raise RuntimeError("Approved adapter distribution has no verified owned files")
    return dist, content_digest(sorted(entries)), frozenset(owned)


def load_approved_factory(installation):
    dist, digest, owned = installed_tree(installation.distribution)
    if dist.version != installation.version or not hmac.compare_digest(digest, installation.tree_digest):
        raise RuntimeError("Approved adapter installed distribution differs from its pinned release")
    module_name, _, attribute = installation.factory.partition(":")
    paths, origin, verified = sys.path, None, {}
    # Unlike util.find_spec("parent.child"), PathFinder does not first execute
    # the parent. Verify every package prefix before importing any adapter code.
    for position in range(1, len(module_name.split(".")) + 1):
        prefix = ".".join(module_name.split(".")[:position])
        spec = PathFinder.find_spec(prefix, paths)
        origin = None if spec is None or spec.origin is None else Path(spec.origin).resolve()
        if origin not in owned:
            raise RuntimeError("Approved adapter import origin is outside its verified distribution")
        origin_digest = hashlib.sha256(origin.read_bytes()).hexdigest()
        pin = (installation.distribution, installation.version, installation.tree_digest, str(origin), origin_digest)
        verified[prefix] = pin
        loaded = sys.modules.get(prefix)
        if loaded is not None and (
            _VERIFIED_IMPORTS.get(prefix) != pin
            or getattr(loaded, "__file__", None) is None or Path(loaded.__file__).resolve() != origin
        ):
            raise RuntimeError("Approved adapter module conflicts with an already imported origin")
        paths = spec.submodule_search_locations
    expected_origin_digest = hashlib.sha256(origin.read_bytes()).hexdigest()
    module = importlib.import_module(module_name)
    if Path(module.__file__).resolve() != origin or hashlib.sha256(origin.read_bytes()).hexdigest() != expected_origin_digest:
        raise RuntimeError("Approved adapter import changed its verified source origin")
    for prefix, pin in verified.items():
        loaded = sys.modules.get(prefix)
        if (loaded is None or getattr(loaded, "__file__", None) is None
                or str(Path(loaded.__file__).resolve()) != pin[3]
                or hashlib.sha256(Path(pin[3]).read_bytes()).hexdigest() != pin[4]):
            raise RuntimeError("Approved adapter package import changed its verified source origin")
    _VERIFIED_IMPORTS.update(verified)
    factory = getattr(module, attribute, None)
    if not callable(factory) or getattr(factory, "__module__", None) != module_name:
        raise RuntimeError("Approved adapter factory is not owned by its verified source module")
    return factory


class KmsSourceVerifier:
    def __init__(self, signers, *, clients=None):
        self.signers = tuple(signers)
        self.clients = dict(clients or {})

    def verify(self, *, authenticated_bytes, signatures):
        trusted = set()
        for signer in self.signers:
            matches = tuple(signature for signature in signatures if signature.keyid == signer.key_arn)
            if len(matches) != 1:
                continue
            client = self.clients.get(signer.key_arn)
            if client is None:
                import boto3

                from agentic_harness.shared.aws import sdk_config
                client = boto3.client("kms", region_name=signer.key_arn.split(":")[3],
                    config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1))
            metadata = client.describe_key(KeyId=signer.key_arn)["KeyMetadata"]
            if (metadata.get("Arn") != signer.key_arn or metadata.get("KeyState") != "Enabled"
                    or metadata.get("KeyUsage") != "SIGN_VERIFY"
                    or signer.signing_algorithm not in metadata.get("SigningAlgorithms", ())):
                continue
            for signature in matches:
                if signature.keyid != signer.key_arn:
                    continue
                try:
                    raw = base64.b64decode(signature.sig + "=" * (-len(signature.sig) % 4),
                                           altchars=b"-_", validate=True)
                    if not 1 <= len(raw) <= 4096:
                        continue
                    result = client.verify(
                        KeyId=signer.key_arn, Message=hashlib.sha256(authenticated_bytes).digest(),
                        MessageType="DIGEST", Signature=raw, SigningAlgorithm=signer.signing_algorithm,
                    )
                    if (result.get("SignatureValid") is True
                            and result.get("KeyId") == signer.key_arn
                            and result.get("SigningAlgorithm") == signer.signing_algorithm):
                        trusted.add(signer.signer_ref)
                        break
                except Exception:
                    continue
        return frozenset(trusted)


def source_expectations(adapter, profile):
    policy = profile.allocation_policy
    return SourceModelExpectations(
        artifact_name=adapter.source.artifact_name,
        signer_builder_pairs=frozenset((s.signer_ref, s.builder_ref) for s in adapter.source.signers),
        build_type=adapter.source.build_type, external_parameters=adapter.source.external_parameters,
        source_repository_uri=adapter.source.repository_uri,
        source_repository_ref=policy.permitted_repository_refs[0], source_policy_ref=policy.source_policy_ref,
        source_revision=profile.source_revision, application_ref=adapter.application_ref,
        environment=adapter.environment, scope_ref=adapter.scope_ref, sdk_release_ref=profile.sdk_release_ref,
    )
