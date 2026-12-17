"""``HookupKit`` v1 and ``PlatformFactsReceipt`` v1 schemas, and the kit generator (plan BLD-1).

Build fills the kit from its CI and pins only Build-owned inputs; live platform
facts (Gateway client, binding state, stack outputs) are never pinned in the
kit, they come from the platform-facts receipt the hook-up flow records per
stage and attempt (race fix CB4).

The generator composes the change-set template, resolves one parameter file per
stage, extracts the IAM and KMS policies, runs lint, guard and IAM analysis
through injected ports, and signs the kit digest with the Build package key.
Every check fails closed. Run it as ``python -m
agentic_harness_delivery.deployment.hookup_kit``.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import Field, model_validator

from agentic_harness.control_plane.registry.registration.manifests import (
    DataClassification,
    RiskTier,
)
from agentic_harness.shared.config.canonical import canonical_bytes, content_digest
from agentic_harness.shared.config.signed import sign_envelope
from agentic_harness.shared.contracts import ImmutableSchema

HOOKUP_KIT_SCHEMA = "aigp.hookup-kit.v1"
# The DSSE payload type the Console's ``verify_kit`` accepts (the hook-up flow reads ``kit.envelope.json``).
KIT_PAYLOAD_TYPE = "application/vnd.aigp.hookup-kit.v1+json"
PLATFORM_FACTS_RECEIPT_SCHEMA = "aigp.platform-facts-receipt.v1"
_DIGEST = r"^sha256:[0-9a-f]{64}$"
_REF = Field(min_length=1, max_length=512)


class KitArtifact(ImmutableSchema):
    name: str = Field(min_length=1, max_length=256)
    digest: str = Field(pattern=_DIGEST)


class DocsManifestPin(ImmutableSchema):
    """The Knowledge Base documents a release ships (DR26): the sha256 of the Build docs manifest file and how many
    documents it lists. A docs change changes the kit digest, so the hook-up flow runs and its Ingest state syncs."""

    digest: str = Field(pattern=_DIGEST)
    documents: int = Field(ge=1, le=10_000)


class HookupKit(ImmutableSchema):
    """What Build hands the hook-up flow for one release of one agent."""

    schema_version: Literal["aigp.hookup-kit.v1"] = HOOKUP_KIT_SCHEMA
    kit_id: str = Field(min_length=1, max_length=256)
    use_case_ref: str = _REF
    agent_ref: str = _REF
    package_ref: str = _REF
    package_digest: str = Field(pattern=_DIGEST)
    signing_key_ref: str = _REF  # the Build package key, never the Control bundle key (T5)
    control_bundle_ref: str = _REF
    approved_bundle_version: int = Field(ge=1)  # every stage deploys on this version (D8)
    control_bundle_digest: str = Field(pattern=_DIGEST)
    release_seq: int = Field(ge=1)
    stages: tuple[str, ...] = Field(min_length=1)
    artifacts: tuple[KitArtifact, ...] = ()
    docs_manifest: DocsManifestPin | None = None  # a kit without a Knowledge Base names none

    @model_validator(mode="after")
    def _check(self) -> HookupKit:
        if len(self.stages) != len(set(self.stages)):
            raise ValueError("kit stages must be unique")
        if len({item.name for item in self.artifacts}) != len(self.artifacts):
            raise ValueError("kit artifact names must be unique")
        return self

    @property
    def digest(self) -> str:
        # Without docs_manifest the digest is the one a kit signed before DR26 had (approvals pin it).
        return content_digest(self.model_dump(mode="json", exclude_none=True))


# --- AWS Agent Registry records: the one contract between Build and Execution -----------------------------------
# Build (use_case_kit.py hookup-request, aigp promote) creates and submits one record per kit artifact in the stage's
# registry and puts ``inputs[REGISTRY_RECORD_IDS]`` into the hook-up request; the hook-up preflight
# (hookup_flow.registry_result) deploys only when every artifact's record is APPROVED. Every record's
# ``customMetadata.artifact_digest`` is the kit digest (``HookupKit.digest``): it covers the package digest, the
# template and every artifact, and one kit digest runs every stage (EXE-4), so a promoted copy keeps it.
REGISTRY_RECORD_IDS = "registry_record_ids"
GATEWAY_TARGET_TYPE = "AWS::BedrockAgentCore::GatewayTarget"


class RegistryArtifactKind(StrEnum):
    AGENT = "agent"  # a Runtime behind its Gateway target: an AGENT record
    MCP = "mcp"  # a Lambda tool Gateway target: an MCP record


class RegistryRecordRef(ImmutableSchema):
    """One entry of ``inputs[REGISTRY_RECORD_IDS]``: the record Build submitted for one kit artifact."""

    record_id: str = Field(pattern=r"^[A-Za-z0-9]{12}$")
    name: str = Field(min_length=1, max_length=256)
    record_version: str = Field(min_length=1, max_length=128)


def registry_artifacts(use_case_ref: str, template: Mapping[str, Any]) -> dict[str, tuple[RegistryArtifactKind, str]]:
    """The kit's registry artifacts, by artifact ref (= record name, stage-independent so promotion finds it):
    ``<use case slug>.<Gateway target logical id>`` -> (kind, logical id). Both Build and Execution derive the set
    from the signed template, so neither can name an artifact the other does not."""
    slug = use_case_ref.split(":", 1)[-1]
    found = {}
    for logical, body in sorted((template.get("Resources") or {}).items()):
        if body.get("Type") != GATEWAY_TARGET_TYPE:
            continue
        target = (body.get("Properties") or {}).get("TargetConfiguration") or {}
        if "AgentcoreRuntime" in (target.get("Http") or {}):
            found[f"{slug}.{logical}"] = (RegistryArtifactKind.AGENT, logical)
        elif "Lambda" in (target.get("Mcp") or {}):
            found[f"{slug}.{logical}"] = (RegistryArtifactKind.MCP, logical)
    return found


class BindingState(StrEnum):
    """A Gateway client binding is created quarantined and verified by read-back (D6)."""

    QUARANTINED = "quarantined"
    VERIFIED = "verified"


class PlatformFact(ImmutableSchema):
    name: str = Field(min_length=1, max_length=256)
    value: str = Field(max_length=4096)
    source_arn: str | None = Field(default=None, min_length=1, max_length=2048)


class PlatformFactsReceipt(ImmutableSchema):
    """Live facts read back from the platform for one stage attempt."""

    schema_version: Literal["aigp.platform-facts-receipt.v1"] = PLATFORM_FACTS_RECEIPT_SCHEMA
    receipt_id: str = Field(min_length=1, max_length=256)
    kit_digest: str = Field(pattern=_DIGEST)
    stage: str = Field(min_length=1, max_length=64)
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(min_length=1, max_length=64)
    release_seq: int = Field(ge=1)
    attempt_seq: int = Field(ge=1)
    client_config_version: int = Field(ge=1)  # per-client config version (T1)
    binding_state: BindingState = BindingState.QUARANTINED
    facts: tuple[PlatformFact, ...] = ()
    observed_at: datetime

    @model_validator(mode="after")
    def _check(self) -> PlatformFactsReceipt:
        if self.observed_at.utcoffset() != timedelta(0):
            raise ValueError("observed_at must be an aware UTC timestamp")
        if len({fact.name for fact in self.facts}) != len(self.facts):
            raise ValueError("platform fact names must be unique")
        return self

    @property
    def digest(self) -> str:
        return content_digest(self)


# --- Kit generator (plan BLD-1) --------------------------------------------------------------

TEMPLATE_S3_LIMIT_BYTES = 1_048_576  # CloudFormation TemplateURL limit
TEMPLATE_INLINE_LIMIT_BYTES = 51_200  # CloudFormation TemplateBody limit; larger kits upload first
BOUNDARY_PARAMETER = "PermissionsBoundaryArn"
KEY_MODE_PARAMETER = "KeyMode"
# Every model call goes through the Gateway inference target (v23); no kit role may call a model.
GATEWAY_ONLY_ACTIONS = (
    "bedrock:InvokeModel",
    "bedrock:InvokeModelWithResponseStream",
    "bedrock:Converse",
    "bedrock:ConverseStream",
)
_PLACEHOLDER = re.compile(
    r"\$\{|<[A-Za-z_ -]+>|\b(?:TODO|TBD|CHANGEME|REPLACE_?ME)\b", re.IGNORECASE
)
_PSEUDO = ("AWS::AccountId", "AWS::Region", "AWS::Partition", "AWS::StackName", "AWS::URLSuffix")


class KitRefused(ValueError):
    """The generator refuses the kit; ``reasons`` lists every failed check."""

    def __init__(self, reasons: list[str], *, analysis: KitIamReport | None = None) -> None:
        super().__init__("hook-up kit refused: " + "; ".join(reasons))
        self.reasons = tuple(reasons)
        self.analysis = analysis


class KitKind(StrEnum):
    USE_CASE = "use_case"
    MCP_SERVER = "mcp_server"


class McpHosting(StrEnum):
    AGENTCORE_RUNTIME = "agentcore_runtime"  # the kit deploys the server on AgentCore Runtime
    ENDPOINT = "endpoint"  # the kit registers an existing endpoint; no Runtime resource


class McpServerKit(ImmutableSchema):
    """The MCP server kit type (v25): shared (hub) or spoke, hosted on Runtime or an existing endpoint."""

    server_id: str = _REF
    level: Literal["hub", "spoke"]
    hosting: McpHosting
    endpoint: str | None = Field(default=None, pattern=r"^https://[^\s/]+(/\S*)?$", max_length=2048)

    @model_validator(mode="after")
    def _check(self) -> McpServerKit:
        if (self.hosting is McpHosting.ENDPOINT) != (self.endpoint is not None):
            raise ValueError(
                "an endpoint-hosted MCP server names its endpoint, a Runtime-hosted one does not"
            )
        return self


class KeyMode(StrEnum):
    PER_USE_CASE = "per_use_case"  # demo: one customer-managed key per use case, rotation off (v24)
    PER_PURPOSE = "per_purpose"  # prod (historic name): the same one key per use case, rotation on (v32)


class KitProfile(ImmutableSchema):
    """The two profile values the generator reads by name, never the mode name."""

    iam_analysis: Literal["block", "report"]
    key_mode: KeyMode


class KitStage(ImmutableSchema):
    name: str = Field(pattern=r"^[a-z][a-z0-9]{0,31}$")
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(pattern=r"^[a-z]{2}(-gov)?-[a-z]+-[0-9]$")
    parameters: dict[str, str] = Field(default_factory=dict)


class KitManifest(ImmutableSchema):
    """What Build declares for one release; only Build-owned inputs (CB4)."""

    kit_id: str = Field(min_length=1, max_length=256)
    kind: KitKind
    use_case_ref: str = _REF
    agent_ref: str = _REF
    package_ref: str = _REF  # the candidate's artifact ref: required (gap 6)
    package_digest: str = Field(
        pattern=_DIGEST
    )  # the candidate's artifact digest: required (gap 6)
    control_bundle_ref: str = _REF
    approved_bundle_version: int = Field(ge=1)
    control_bundle_digest: str = Field(pattern=_DIGEST)
    release_seq: int = Field(ge=1)
    stack_name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9-]{0,127}$")
    templates: tuple[str, ...] = Field(min_length=1)  # base template first, then fragments
    stages: tuple[KitStage, ...] = Field(min_length=1)
    mcp_server: McpServerKit | None = None
    docs_manifest: DocsManifestPin | None = None
    # Registry record metadata (Agent Registry customMetadata, at most 128 characters a value). Optional here so a
    # kit signed before them still loads; the hook-up request refuses a kit without them (registry_requirements).
    owner: str | None = Field(default=None, min_length=1, max_length=128)
    owner_contact: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, min_length=1, max_length=4096)
    risk_tier: RiskTier | None = None
    keywords: tuple[str, ...] = Field(default=(), max_length=32)
    data_classification: DataClassification | None = None

    @model_validator(mode="after")
    def _check(self) -> KitManifest:
        if len({stage.name for stage in self.stages}) != len(self.stages):
            raise ValueError("kit stages must be unique")
        if (self.kind is KitKind.MCP_SERVER) != (self.mcp_server is not None):
            raise ValueError("an mcp_server kit declares mcp_server; a use_case kit does not")
        return self


class KitControlInputs(ImmutableSchema):
    """Values taken from the verified Control bundle, never from the Builder's manifest."""

    permissions_boundary_arn: str = Field(pattern=r"^arn:aws[a-z-]*:iam::[0-9]{12}:policy/\S+$")
    denied_actions: tuple[str, ...] = Field(min_length=1, max_length=500)
    bundle_signing_key_refs: tuple[str, ...] = Field(min_length=1)  # T5: the kit never uses these


class KitIamCheck(StrEnum):
    """Same values as the Console's ``IamCheck`` (BLD-4 reads the report)."""

    VALIDATE_POLICY = "validate_policy"
    PERMISSIONS_BOUNDARY = "permissions_boundary"
    ACCESS_NOT_GRANTED = "check_access_not_granted"
    NO_NEW_ACCESS = "check_no_new_access"
    UNUSED_ACCESS = "unused_access"
    EXTERNAL_ACCESS = "external_access"


# Blocking in both profiles (v23); the rest follow iam_analysis. ValidatePolicy blocks on ERROR only.
REQUIRED_KIT_IAM_CHECKS = frozenset(
    {KitIamCheck.VALIDATE_POLICY, KitIamCheck.PERMISSIONS_BOUNDARY, KitIamCheck.ACCESS_NOT_GRANTED}
)


class KitIamFinding(ImmutableSchema):
    check: KitIamCheck
    resource_ref: str = _REF
    finding_type: str = Field(default="ERROR", max_length=64)
    issue_code: str = Field(default="", max_length=256)
    actions: tuple[str, ...] = Field(default=(), max_length=100)


class KitIamReport(ImmutableSchema):
    """Field for field the Console's ``IamAnalysisReport`` (``subject_kind`` is ``kit``)."""

    subject_kind: Literal["kit"] = "kit"
    subject_digest: str = Field(pattern=_DIGEST)  # digest of the composed template
    checks_run: tuple[KitIamCheck, ...] = Field(min_length=1)
    denied_actions: tuple[str, ...] = Field(default=(), max_length=500)
    findings: tuple[KitIamFinding, ...] = Field(default=(), max_length=200)

    def blocking(self, iam_analysis: str) -> tuple[KitIamFinding, ...]:
        """Findings that refuse the kit; an unknown ``iam_analysis`` value blocks everything."""

        return tuple(
            item
            for item in self.findings
            if (item.check is not KitIamCheck.VALIDATE_POLICY or item.finding_type == "ERROR")
            and (item.check in REQUIRED_KIT_IAM_CHECKS or iam_analysis != "report")
        )


class KitPolicy(ImmutableSchema):
    """One policy document from the composed template, resolved for analysis."""

    name: str = Field(min_length=1, max_length=512)  # LogicalId[/PolicyName]
    kind: Literal["identity", "trust", "key"]
    document: dict[str, Any]


class PolicyChecks(Protocol):
    """The Access Analyzer methods of the IAM provider (``AwsIamProvider`` satisfies it)."""

    def validate_policy(
        self, document: Mapping[str, Any], *, policy_type: Any
    ) -> tuple[Any, ...]: ...

    def check_no_new_access(
        self, document: Mapping[str, Any], *, existing_document: Mapping[str, Any], policy_type: Any
    ) -> Any: ...

    def check_access_not_granted(
        self, document: Mapping[str, Any], *, actions: tuple[str, ...], policy_type: Any
    ) -> Any: ...

    def check_no_public_access(self, document: Mapping[str, Any], *, resource_type: str) -> Any: ...


class TemplateChecker(Protocol):
    """cfn-lint and cfn-guard on the composed template; returns findings, empty when clean."""

    def __call__(self, template: Mapping[str, Any]) -> list[str]: ...


class KitSigner(Protocol):
    """``AwsKmsManifestSigner`` satisfies it (the Build package key)."""

    @property
    def algorithm(self) -> str: ...

    @property
    def key_id(self) -> str: ...

    def sign(self, payload: bytes) -> bytes: ...


class GeneratedKit(ImmutableSchema):
    kit: HookupKit
    files: dict[str, str]  # relative path -> exact file text; every one is a kit artifact
    signature: dict[str, str]
    envelope: str  # the DSSE envelope over the kit JSON: what the hook-up flow verifies
    analysis: KitIamReport


class _CfnLoader(yaml.SafeLoader):
    pass


def _intrinsic(loader: yaml.SafeLoader, tag: str, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    if tag == "GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {tag if tag in {"Ref", "Condition"} else f"Fn::{tag}": value}


_CfnLoader.add_multi_constructor("!", _intrinsic)


def load_template(text: str) -> dict[str, Any]:
    """Parse a CloudFormation YAML or JSON template, short-form intrinsics included."""

    value = yaml.load(text, Loader=_CfnLoader)  # noqa: S506 - SafeLoader subclass
    if not isinstance(value, dict) or not isinstance(value.get("Resources"), dict):
        raise KitRefused(["a kit template must be a mapping with Resources"])
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _file_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def compose_templates(templates: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge the base template and its fragments; a logical ID defined twice is refused."""

    composed: dict[str, Any] = {"AWSTemplateFormatVersion": "2010-09-09"}
    reasons = []
    for index, template in enumerate(templates):
        for key, value in template.items():
            if isinstance(value, dict):
                section = composed.setdefault(key, {})
                for name in sorted(set(section) & set(value)):
                    reasons.append(f"{key}.{name} is defined twice (template {index + 1})")
                section.update(value)
            elif key in composed and composed[key] != value and key != "Description":
                reasons.append(f"{key} differs between templates")
            else:
                composed.setdefault(key, value)
    if reasons:
        raise KitRefused(reasons)
    return composed


def _resolve_stage_parameters(
    template: Mapping[str, Any],
    stage: KitStage,
    injected: Mapping[str, str],
) -> dict[str, str]:
    declared = template.get("Parameters") or {}
    reasons = [
        f"{stage.name}: unknown parameter {name}"
        for name in sorted(set(stage.parameters) - set(declared))
    ]
    for name, value in injected.items():
        if name in stage.parameters and stage.parameters[name] != value:
            reasons.append(f"{stage.name}: {name} is set by the platform and cannot be overridden")
    values = {**stage.parameters, **{k: v for k, v in injected.items() if k in declared}}
    for name, spec in declared.items():
        if name not in values and "Default" not in (spec or {}):
            reasons.append(f"{stage.name}: parameter {name} has no value")
    reasons += [
        f"{stage.name}: parameter {name} is a placeholder"
        for name, value in values.items()
        if not str(value).strip() or _PLACEHOLDER.search(str(value))
    ]
    if reasons:
        raise KitRefused(reasons)
    return dict(sorted(values.items()))


class _Resolver:
    """Resolve intrinsics for analysis only. Unknown values become ``*`` (more access, never less)."""

    # shortcut: covers Ref, Sub, GetAtt (role ARNs), If, Join, Select and the condition functions
    # the kit templates use; add a function when a template needs it.

    def __init__(
        self, template: Mapping[str, Any], stage: KitStage, parameters: Mapping[str, str]
    ) -> None:
        declared = template.get("Parameters") or {}
        self._values: dict[str, Any] = {
            name: "*"
            if str(spec.get("Type", "")).startswith("AWS::SSM::")
            else parameters.get(name, spec.get("Default"))
            for name, spec in declared.items()
        }
        self._values |= {
            "AWS::AccountId": stage.account_id,
            "AWS::Region": stage.region,
            "AWS::Partition": "aws",
            "AWS::StackName": "*",
            "AWS::URLSuffix": "amazonaws.com",
        }
        self._resources = template.get("Resources") or {}
        self._conditions = template.get("Conditions") or {}
        self._stage = stage

    def condition(self, name: str) -> bool:
        return bool(self.value(self._conditions[name]))

    def included(self, body: Mapping[str, Any]) -> bool:
        return "Condition" not in body or self.condition(body["Condition"])

    def _ref(self, name: str) -> Any:
        if name in self._values:
            return self._values[name]
        return "*"

    def _arn(self, logical_id: str) -> str:
        body = self._resources.get(logical_id) or {}
        if body.get("Type") == "AWS::IAM::Role":
            role_name = self.value((body.get("Properties") or {}).get("RoleName", logical_id))
            return f"arn:aws:iam::{self._stage.account_id}:role/{role_name}"
        return "*"

    def value(self, item: Any) -> Any:
        if isinstance(item, list):
            return [
                resolved
                for resolved in (self.value(entry) for entry in item)
                if resolved is not _NO_VALUE
            ]
        if not isinstance(item, dict):
            return item
        if len(item) == 1:
            ((key, arg),) = item.items()
            if key == "Ref":
                return _NO_VALUE if arg == "AWS::NoValue" else self._ref(arg)
            if key == "Fn::GetAtt":
                name, attribute = arg if isinstance(arg, list) else str(arg).split(".", 1)
                return self._arn(name) if attribute == "Arn" else "*"
            if key == "Fn::Sub":
                text, extra = (arg, {}) if isinstance(arg, str) else (arg[0], arg[1])
                local = {name: self.value(value) for name, value in extra.items()}

                def replace(match: re.Match[str]) -> str:
                    name = match.group(1)
                    if name in local:
                        return str(local[name])
                    if "." in name:
                        logical_id, attribute = name.split(".", 1)
                        return self._arn(logical_id) if attribute == "Arn" else "*"
                    return str(self._ref(name))

                return re.sub(r"\$\{([^}!]+)\}", replace, text)
            if key == "Fn::If":
                return self.value(arg[1] if self.condition(arg[0]) else arg[2])
            if key == "Fn::Join":
                return str(arg[0]).join(str(part) for part in self.value(arg[1]))
            if key == "Fn::Select":
                return self.value(arg[1])[int(self.value(arg[0]))]
            if key == "Fn::Equals":
                return self.value(arg[0]) == self.value(arg[1])
            if key == "Fn::Not":
                return not self.value(arg[0])
            if key == "Fn::And":
                return all(self.value(part) for part in arg)
            if key == "Fn::Or":
                return any(self.value(part) for part in arg)
            if key == "Condition":
                return self.condition(arg)
            if key.startswith("Fn::"):
                return "*"
        return {
            key: resolved
            for key, value in item.items()
            if (resolved := self.value(value)) is not _NO_VALUE
        }


_NO_VALUE = object()


def extract_policies(template: Mapping[str, Any], resolver: _Resolver) -> tuple[KitPolicy, ...]:
    """Every IAM and KMS policy in the composed template, resolved for one stage."""

    policies = []
    for logical_id, body in sorted((template.get("Resources") or {}).items()):
        if not resolver.included(body):
            continue
        kind, props = body.get("Type"), resolver.value(body.get("Properties") or {})
        if kind == "AWS::IAM::Role":
            policies.append(
                KitPolicy(name=logical_id, kind="trust", document=props["AssumeRolePolicyDocument"])
            )
            for item in props.get("Policies") or ():
                policies.append(
                    KitPolicy(
                        name=f"{logical_id}/{item['PolicyName']}",
                        kind="identity",
                        document=item["PolicyDocument"],
                    )
                )
        elif kind in {"AWS::IAM::ManagedPolicy", "AWS::IAM::Policy", "AWS::IAM::RolePolicy"}:
            policies.append(
                KitPolicy(name=logical_id, kind="identity", document=props["PolicyDocument"])
            )
        elif kind == "AWS::KMS::Key":
            policies.append(KitPolicy(name=logical_id, kind="key", document=props["KeyPolicy"]))
    return tuple(policies)


def _statements(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    statements = document.get("Statement") or []
    return [statements] if isinstance(statements, Mapping) else list(statements)


def _as_tuple(value: Any) -> tuple[str, ...]:
    return (value,) if isinstance(value, str) else tuple(str(item) for item in value or ())


def _knowledge_base_service_roles(policies: tuple[KitPolicy, ...]) -> set[str]:
    """Roles only the Bedrock service assumes (Knowledge Base ingestion embeddings)."""

    roles = set()
    for policy in policies:
        statements = _statements(policy.document)
        principals = [statement.get("Principal") for statement in statements]
        if (
            policy.kind == "trust"
            and principals
            and all(
                isinstance(item, Mapping)
                and set(item) == {"Service"}
                and _as_tuple(item["Service"]) == ("bedrock.amazonaws.com",)
                for item in principals
            )
        ):
            roles.add(policy.name)
    return roles


def roles_without_boundary(template: Mapping[str, Any], resolver: _Resolver) -> list[str]:
    """Roles that do not carry the Control permissions boundary parameter (blocks in both profiles)."""

    return sorted(
        name
        for name, body in (template.get("Resources") or {}).items()
        if body.get("Type") == "AWS::IAM::Role"
        and resolver.included(body)
        and (body.get("Properties") or {}).get("PermissionsBoundary") != {"Ref": BOUNDARY_PARAMETER}
    )


def structural_findings(
    template: Mapping[str, Any], resolver: _Resolver, manifest: KitManifest
) -> list[str]:
    """Offline checks that block in both profiles: no direct model call, and the kit kind's shape."""

    findings = []
    resources = {
        name: body
        for name, body in (template.get("Resources") or {}).items()
        if resolver.included(body)
    }
    policies = extract_policies(template, resolver)
    service_roles = _knowledge_base_service_roles(policies)
    for policy in policies:
        if policy.kind == "trust":
            continue
        for statement in _statements(policy.document):
            if statement.get("Effect") != "Allow":
                continue
            # An Allow with NotAction grants every action it does not name.
            patterns, negated = (
                (_as_tuple(statement["NotAction"]), True)
                if "NotAction" in statement
                else (_as_tuple(statement.get("Action")), False)
            )
            granted = [
                action
                for action in GATEWAY_ONLY_ACTIONS
                if negated
                != any(fnmatch.fnmatchcase(action.lower(), item.lower()) for item in patterns)
            ]
            targets = _as_tuple(statement.get("Resource"))
            embeddings_only = (
                policy.name.split("/", 1)[0] in service_roles
                and granted == ["bedrock:InvokeModel"]
                and not negated
                and targets
                and all(":foundation-model/" in item for item in targets)
            )
            if granted and not embeddings_only:
                findings.append(
                    f"model_route: {policy.name} grants {', '.join(granted)}; "
                    "models are called through the Gateway only"
                )
    runtimes = [
        name
        for name, body in resources.items()
        if body.get("Type") == "AWS::BedrockAgentCore::Runtime"
    ]
    if manifest.mcp_server is not None:
        if manifest.mcp_server.hosting is McpHosting.AGENTCORE_RUNTIME and len(runtimes) != 1:
            findings.append(
                "mcp_server: a Runtime-hosted MCP server kit deploys exactly one AgentCore Runtime"
            )
        if manifest.mcp_server.hosting is McpHosting.ENDPOINT and runtimes:
            findings.append(
                "mcp_server: an endpoint-hosted MCP server kit deploys no AgentCore Runtime"
            )
    return findings


def analyze_policies(
    checks: PolicyChecks,
    policies: tuple[KitPolicy, ...],
    *,
    subject_digest: str,
    denied_actions: tuple[str, ...],
    baseline: Mapping[str, Mapping[str, Any]] | None,
    roles_missing_boundary: list[str],
) -> KitIamReport:
    """Access Analyzer on every kit policy. Custom checks are charged per call: kits and plans only."""

    from agentic_harness_delivery.iam.contracts import (
        AwsPolicyType,  # lazy: IAM owns policy semantics
    )

    findings: list[KitIamFinding] = [
        KitIamFinding(
            check=KitIamCheck.PERMISSIONS_BOUNDARY, resource_ref=name, issue_code="MISSING_BOUNDARY"
        )
        for name in roles_missing_boundary
    ]
    checks_run = [
        KitIamCheck.VALIDATE_POLICY,
        KitIamCheck.PERMISSIONS_BOUNDARY,
        KitIamCheck.ACCESS_NOT_GRANTED,
        KitIamCheck.EXTERNAL_ACCESS,
    ]
    if baseline is not None:
        checks_run.append(KitIamCheck.NO_NEW_ACCESS)

    def failed(
        check: KitIamCheck, policy: KitPolicy, result: Any, actions: tuple[str, ...] = ()
    ) -> None:
        if not result.passed:
            findings.append(
                KitIamFinding(
                    check=check,
                    resource_ref=policy.name,
                    issue_code="; ".join(result.reasons)[:256] or "FAIL",
                    actions=actions,
                )
            )

    for policy in policies:
        if policy.kind in {"identity", "trust"}:
            policy_type = (
                AwsPolicyType.IDENTITY_POLICY
                if policy.kind == "identity"
                else AwsPolicyType.TRUST_POLICY
            )
            for item in checks.validate_policy(policy.document, policy_type=policy_type):
                findings.append(
                    KitIamFinding(
                        check=KitIamCheck.VALIDATE_POLICY,
                        resource_ref=policy.name,
                        finding_type=item.finding_type,
                        issue_code=item.issue_code,
                    )
                )
        if policy.kind == "identity":
            failed(
                KitIamCheck.ACCESS_NOT_GRANTED,
                policy,
                checks.check_access_not_granted(
                    policy.document,
                    actions=denied_actions,
                    policy_type=AwsPolicyType.IDENTITY_POLICY,
                ),
                denied_actions[:100],
            )
            if baseline is not None and policy.name in baseline:
                failed(
                    KitIamCheck.NO_NEW_ACCESS,
                    policy,
                    checks.check_no_new_access(
                        policy.document,
                        existing_document=baseline[policy.name],
                        policy_type=AwsPolicyType.IDENTITY_POLICY,
                    ),
                )
            elif baseline is not None:
                findings.append(
                    KitIamFinding(
                        check=KitIamCheck.NO_NEW_ACCESS,
                        resource_ref=policy.name,
                        issue_code="NOT_IN_APPROVED_BASELINE",
                    )
                )
        else:
            resource_type = (
                "AWS::IAM::AssumeRolePolicyDocument" if policy.kind == "trust" else "AWS::KMS::Key"
            )
            failed(
                KitIamCheck.EXTERNAL_ACCESS,
                policy,
                checks.check_no_public_access(policy.document, resource_type=resource_type),
            )
    if len(findings) > 200:
        raise KitRefused(
            [f"{len(findings)} IAM findings exceed the report limit of 200; fix the policies first"]
        )
    return KitIamReport(
        subject_digest=subject_digest,
        checks_run=tuple(checks_run),
        denied_actions=denied_actions,
        findings=tuple(findings),
    )


def generate_kit(
    manifest: KitManifest,
    templates: list[dict[str, Any]],
    *,
    profile: KitProfile,
    control: KitControlInputs,
    checks: PolicyChecks,
    template_checker: TemplateChecker,
    signer: KitSigner,
    baseline: Mapping[str, Mapping[str, Any]] | None = None,
    declarations: Mapping[str, Any] | None = None,
) -> GeneratedKit:
    """Build and sign one hook-up kit; raises ``KitRefused`` on any failed check."""

    if signer.key_id in control.bundle_signing_key_refs:
        raise KitRefused(
            ["the kit is signed with the Build package key, never a Control bundle key (T5)"]
        )
    template = compose_templates(templates)
    template_text = _canonical_json(template)
    if len(template_text.encode("utf-8")) > TEMPLATE_S3_LIMIT_BYTES:
        raise KitRefused(
            [
                f"the composed template exceeds the {TEMPLATE_S3_LIMIT_BYTES}-byte CloudFormation limit"
            ]
        )
    injected = {
        BOUNDARY_PARAMETER: control.permissions_boundary_arn,
        KEY_MODE_PARAMETER: profile.key_mode.value,
    }
    if BOUNDARY_PARAMETER not in (template.get("Parameters") or {}) and any(
        body.get("Type") == "AWS::IAM::Role" for body in template["Resources"].values()
    ):
        raise KitRefused([f"a kit that creates roles declares the {BOUNDARY_PARAMETER} parameter"])
    parameters = {
        stage.name: _resolve_stage_parameters(template, stage, injected)
        for stage in manifest.stages
    }
    first = manifest.stages[0]
    # shortcut: the analysis resolves the first stage only; stages differ by account, Region and names.
    resolver = _Resolver(template, first, parameters[first.name])
    refused = [f"lint or guard: {item}" for item in template_checker(template)]
    refused += structural_findings(template, resolver, manifest)
    if refused:
        raise KitRefused(refused)
    policies = extract_policies(template, resolver)
    analysis = analyze_policies(
        checks,
        policies,
        subject_digest=_file_digest(template_text),
        denied_actions=control.denied_actions,
        baseline=baseline,
        roles_missing_boundary=roles_without_boundary(template, resolver),
    )
    files = {
        "template.json": template_text,
        "kit-manifest.json": _canonical_json(
            {
                "manifest": manifest.model_dump(mode="json"),
                "profile": profile.model_dump(mode="json"),
                "control": control.model_dump(mode="json"),
                "template_body": "inline"
                if len(template_text.encode("utf-8")) <= TEMPLATE_INLINE_LIMIT_BYTES
                else "s3",
                # The guard files the template passed, by digest: the hook-up flow refuses any but AIGP's own.
                "guard_rules": dict(getattr(template_checker, "rules", {})),
            }
        ),
        "policies.json": _canonical_json([item.model_dump(mode="json") for item in policies]),
        "analysis.json": _canonical_json(analysis.model_dump(mode="json")),
        # The sinks and identity providers the kit declares; the flow checks them against the bundle (F9).
        "declarations.json": _canonical_json(dict(declarations or {})),
        **{
            f"parameters/{name}.json": _canonical_json(
                [{"ParameterKey": k, "ParameterValue": v} for k, v in values.items()]
            )
            for name, values in parameters.items()
        },
    }
    blocking = analysis.blocking(profile.iam_analysis)
    if blocking:
        raise KitRefused(
            [
                f"iam {item.check.value}: {item.resource_ref} {item.issue_code}".strip()
                for item in blocking
            ],
            analysis=analysis,
        )
    kit = HookupKit(
        kit_id=manifest.kit_id,
        use_case_ref=manifest.use_case_ref,
        agent_ref=manifest.agent_ref,
        package_ref=manifest.package_ref,
        package_digest=manifest.package_digest,
        signing_key_ref=signer.key_id,
        control_bundle_ref=manifest.control_bundle_ref,
        approved_bundle_version=manifest.approved_bundle_version,
        control_bundle_digest=manifest.control_bundle_digest,
        release_seq=manifest.release_seq,
        stages=tuple(stage.name for stage in manifest.stages),
        docs_manifest=manifest.docs_manifest,
        artifacts=tuple(
            KitArtifact(name=name, digest=_file_digest(text))
            for name, text in sorted(files.items())
        ),
    )
    signature = signer.sign(canonical_bytes(kit))
    envelope = sign_envelope(canonical_bytes(kit), payload_type=KIT_PAYLOAD_TYPE, signer=signer)
    return GeneratedKit(
        kit=kit,
        files=files,
        signature={
            "kit_digest": kit.digest,
            "key_id": signer.key_id,
            "algorithm": signer.algorithm,
            "signature": base64.b64encode(signature).decode("ascii"),
        },
        envelope=envelope.decode("utf-8"),
        analysis=analysis,
    )


def write_kit(generated: GeneratedKit, out_dir: Path) -> None:
    """Write the kit files, ``kit.json``, ``kit.sig.json`` and ``kit.envelope.json``; the directory must be empty."""

    if out_dir.exists() and any(out_dir.iterdir()):
        raise KitRefused([f"{out_dir} is not empty; a kit is written once"])
    for name, text in {
        **generated.files,
        "kit.json": _canonical_json(generated.kit.model_dump(mode="json")),
        "kit.sig.json": _canonical_json(generated.signature),
        "kit.envelope.json": generated.envelope,
    }.items():
        path = out_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class CfnLintGuardChecker:
    """cfn-lint plus cfn-guard on the composed template, as ``tools/check_cfn.py`` runs them."""

    def __init__(
        self,
        guard_files: tuple[Path, ...],
        *,
        lint_binary: str = "cfn-lint",
        guard_binary: str = "cfn-guard",
    ) -> None:
        if not guard_files:
            raise ValueError("at least one guard file is required (G3)")
        self._guards = guard_files
        self._lint = lint_binary
        self._guard = guard_binary
        self.rules = {
            path.name: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() for path in guard_files
        }

    def __call__(self, template: Mapping[str, Any]) -> list[str]:
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "kit-template.json"
            path.write_text(json.dumps(template, indent=1), encoding="utf-8")
            findings = []
            lint = subprocess.run(
                [self._lint, "--format", "parseable", "--", str(path)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if lint.returncode != 0:
                findings.append(f"cfn-lint: {lint.stdout}{lint.stderr}".strip())
            rules = [arg for guard in self._guards for arg in ("--rules", str(guard))]
            guard = subprocess.run(
                [
                    self._guard,
                    "validate",
                    *rules,
                    "--data",
                    str(path),
                    "--show-summary",
                    "fail",
                    "--output-format",
                    "single-line-summary",
                ],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if guard.returncode != 0:
                findings.append(f"cfn-guard: {guard.stdout}{guard.stderr}".strip())
            return findings


def main(argv: list[str] | None = None) -> int:
    """CLI: Build's CI runs it on its manifest and the bundle values; exit 1 on refusal."""

    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="python -m agentic_harness_delivery.deployment.hookup_kit"
    )
    parser.add_argument(
        "--manifest", type=Path, required=True, help="Build's kit manifest (YAML or JSON)."
    )
    parser.add_argument(
        "--control-inputs",
        type=Path,
        required=True,
        help="Boundary, denied actions and bundle keys from the verified Control bundle (JSON).",
    )
    parser.add_argument("--iam-analysis", choices=("block", "report"), required=True)
    parser.add_argument("--key-mode", choices=[item.value for item in KeyMode], required=True)
    parser.add_argument(
        "--signing-key-arn", required=True, help="The Build package key (asymmetric KMS)."
    )
    parser.add_argument("--region", required=True)
    parser.add_argument("--guard", type=Path, action="append", required=True)
    parser.add_argument(
        "--baseline", type=Path, help="Approved policies by name (JSON) for CheckNoNewAccess."
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    from agentic_harness_delivery.cd.integrations.aws.kms_signing import AwsKmsManifestSigner
    from agentic_harness_delivery.iam.providers.aws import AwsIamProvider

    manifest_data = yaml.safe_load(args.manifest.read_text(encoding="utf-8"))
    manifest = KitManifest.model_validate(manifest_data)
    templates = [
        load_template((args.manifest.parent / item).read_text(encoding="utf-8"))
        for item in manifest.templates
    ]
    try:
        generated = generate_kit(
            manifest,
            templates,
            profile=KitProfile(iam_analysis=args.iam_analysis, key_mode=args.key_mode),
            control=KitControlInputs.model_validate_json(
                args.control_inputs.read_text(encoding="utf-8")
            ),
            checks=AwsIamProvider.from_environment(args.region),
            template_checker=CfnLintGuardChecker(tuple(args.guard)),
            signer=AwsKmsManifestSigner(key_arn=args.signing_key_arn, region_name=args.region),
            baseline=json.loads(args.baseline.read_text(encoding="utf-8"))
            if args.baseline
            else None,
        )
    except KitRefused as refused:
        if refused.analysis is not None:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "analysis.json").write_text(
                _canonical_json(refused.analysis.model_dump(mode="json")), encoding="utf-8"
            )
        print(json.dumps({"refused": list(refused.reasons)}, indent=2), file=sys.stderr)
        return 1
    write_kit(generated, args.out)
    print(json.dumps({"kit_digest": generated.kit.digest, "out": str(args.out)}))
    return 0


__all__ = [
    "HOOKUP_KIT_SCHEMA",
    "KIT_PAYLOAD_TYPE",
    "PLATFORM_FACTS_RECEIPT_SCHEMA",
    "BindingState",
    "DocsManifestPin",
    "CfnLintGuardChecker",
    "GeneratedKit",
    "HookupKit",
    "KeyMode",
    "KitArtifact",
    "KitControlInputs",
    "KitIamCheck",
    "KitIamFinding",
    "KitIamReport",
    "KitKind",
    "KitManifest",
    "KitPolicy",
    "KitProfile",
    "KitRefused",
    "KitStage",
    "McpHosting",
    "REGISTRY_RECORD_IDS",
    "RegistryArtifactKind",
    "RegistryRecordRef",
    "registry_artifacts",
    "McpServerKit",
    "PlatformFact",
    "PlatformFactsReceipt",
    "compose_templates",
    "generate_kit",
    "load_template",
    "main",
    "write_kit",
]


if __name__ == "__main__":
    raise SystemExit(main())
