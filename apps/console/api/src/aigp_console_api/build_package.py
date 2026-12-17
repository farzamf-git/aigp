"""Build › Onboard a build steps 4 (Memory) and 7 (Package): read-only views of one approved hook-up.

Owner: Build. Everything is found from the approved hook-up record (``state.hookups``, the latest pointer of a
use case's stage), never by scanning: the kit's pinned artifacts under ``hookup-kits/<kit digest>/`` in the
use case's source bucket, the signed package (image) digest from the kit envelope, the use-case key the signed
``parameters/<stage>.json`` names, and the stage stack's ``MemoryId`` output. Only the one configured Build source
bucket is read, and only a key that the use case's own stage stack outputs (``UseCaseKeyArn``) and the signed
parameters both name is described, so the view never shows another use case's objects or key.

Memory strategies are a kit value (decision 12 Dec): the kit's ``AWS::BedrockAgentCore::Memory`` resource owns
``MemoryStrategies`` and the hook-up gate checks them against the hub memory rules (``hookup_flow.memory_results``,
CTL-8). So no Console route calls ``UpdateMemory``: that would drift the stage stack from its signed kit. The
strategy draft returns the kit change for the developer to commit, checked by the same gate code.

Fail closed: an AWS error other than "this object or version does not exist" is raised with its code and message
unmasked (the route answers 502); a missing object is reported as ``missing``, never as verified.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from typing import Any, Literal

from pydantic import Field

from agentic_harness.core.control_bundle import ControlBundle, MemoryStrategyType
from agentic_harness.shared.config.canonical import parse_finite_json
from agentic_harness.shared.config.compiled import MAX_ARTIFACT_BYTES
from agentic_harness.shared.config.signed import SignedEnvelope
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment.hookup_kit import HookupKit
from aigp_console_api.build_review import RuleResult
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.onboarding.hookup_lambda import stack_name

KIT_PREFIX = "hookup-kits/"
_MISSING = frozenset({"NoSuchKey", "NoSuchVersion", "404"})
# The kit's CloudFormation strategy property names (hookup_flow._CFN_STRATEGY_TYPES, inverted).
CFN_STRATEGY = {
    MemoryStrategyType.SEMANTIC: "SemanticMemoryStrategy",
    MemoryStrategyType.SUMMARIZATION: "SummaryMemoryStrategy",
    MemoryStrategyType.USER_PREFERENCE: "UserPreferenceMemoryStrategy",
    MemoryStrategyType.EPISODIC: "EpisodicMemoryStrategy",
}


class PackageRefused(ValueError):
    """The approved record does not name what this view reads (route answers 409)."""


class AwsReadError(RuntimeError):
    """An AWS read failed for a reason other than absence; the message carries AWS's code and text unmasked."""


# One kit artifact with its pinned S3 location and digest.
class ArtifactEvidence(ImmutableSchema):
    name: str
    bucket: str
    key: str
    version_id: str
    sha256: str  # the pin's digest
    status: Literal["verified", "differs", "missing"]
    size_bytes: int | None = None
    detail: str = ""


# State, manager and rotation of the use case's KMS key.
class KeyEvidence(ImmutableSchema):
    key_arn: str
    key_state: str
    key_manager: str
    rotation_enabled: bool
    rotation_period_days: int | None = None
    # Use-case keys carry no alias (KMS matrix use-case-key.UseCaseKey); the ARN is the reference.
    alias: str | None = None


# The Build package of one hook-up: artifacts, key and stage stack.
class PackageView(ImmutableSchema):
    hookup_ref: str
    use_case_ref: str
    stage: str
    kit_digest: str
    package_ref: str
    package_digest: str  # the signed image digest the kit pins
    image_uri: str | None = None
    artifacts: tuple[ArtifactEvidence, ...]
    keys: tuple[KeyEvidence, ...]


# One strategy of the stage's AgentCore Memory.
class MemoryStrategyView(ImmutableSchema):
    strategy_id: str
    name: str
    type: str
    status: str | None = None
    namespaces: tuple[str, ...] = ()


# The stage's AgentCore Memory and its strategies.
class MemoryView(ImmutableSchema):
    hookup_ref: str
    stack_name: str
    memory_id: str
    status: str
    strategies: tuple[MemoryStrategyView, ...]


# A Memory strategy to draft into the kit (the route writes no AWS resource).
class StrategyDraftRequest(ImmutableSchema):
    type: MemoryStrategyType = Field(description="CUSTOM needs a model configuration: write it in the kit by hand.")
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$")
    namespaces: tuple[str, ...] = Field(min_length=1, max_length=1)
    record_expiry_days: int | None = Field(default=None, ge=31, le=365)


class StrategyDraft(ImmutableSchema):
    """The kit change to commit: Build owns MemoryStrategies; no Console route mutates Memory."""

    resource: str  # the Memory resource's logical id in the signed kit template
    entry: dict[str, Any]  # the one new MemoryStrategies item
    memory_strategies: list[dict[str, Any]]  # the resource's whole list after the change
    check: RuleResult  # the hook-up gate's memory rule on the changed template


def _error(operation: str, target: str, error: Exception) -> AwsReadError:
    detail = getattr(error, "response", {}).get("Error", {})
    return AwsReadError(f"{operation} {target}: {detail.get('Code') or type(error).__name__}: "
                        f"{detail.get('Message') or error}")


def _code(error: Exception) -> str:
    return str(getattr(error, "response", {}).get("Error", {}).get("Code", ""))


class AwsBuildPackageReader:
    """Read-only S3, KMS, CloudFormation and AgentCore Memory calls; any client may be a test fake."""

    def __init__(self, *, bucket: str, s3, kms, cloudformation, memory) -> None:
        self.bucket = bucket  # the Build source bucket (console.yaml BuildSourceBucketName); no other is read
        self._s3, self._kms, self._cloudformation, self._memory = s3, kms, cloudformation, memory

    def object(self, bucket: str, key: str, version_id: str) -> bytes | None:
        """The exact version's bytes; None only when the object or version does not exist."""
        try:
            return self._s3.get_object(Bucket=bucket, Key=key, VersionId=version_id)["Body"].read(MAX_ARTIFACT_BYTES + 1)
        except Exception as error:
            if _code(error) in _MISSING:
                return None
            raise _error("s3:GetObject", f"s3://{bucket}/{key}?versionId={version_id}", error) from error

    def key(self, arn: str) -> KeyEvidence:
        """Read the key's metadata and rotation status."""
        try:
            metadata = self._kms.describe_key(KeyId=arn)["KeyMetadata"]
            rotation = self._kms.get_key_rotation_status(KeyId=arn)
        except Exception as error:
            raise _error("kms:DescribeKey/GetKeyRotationStatus", arn, error) from error
        return KeyEvidence(key_arn=metadata["Arn"], key_state=metadata["KeyState"], key_manager=metadata["KeyManager"],
                           rotation_enabled=bool(rotation["KeyRotationEnabled"]),
                           rotation_period_days=rotation.get("RotationPeriodInDays"))

    def stack_outputs(self, name: str) -> dict[str, str] | None:
        """The stack's outputs, or None when the stack does not exist."""
        try:
            (stack,) = self._cloudformation.describe_stacks(StackName=name)["Stacks"]
        except Exception as error:
            if _code(error) == "ValidationError" and "does not exist" in str(error):
                return None
            raise _error("cloudformation:DescribeStacks", name, error) from error
        return {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs") or ()}

    def memory(self, memory_id: str) -> dict:
        """Read the AgentCore Memory by its ID."""
        try:
            return self._memory.get_memory(memoryId=memory_id)["memory"]
        except Exception as error:
            raise _error("bedrock-agentcore:GetMemory", memory_id, error) from error


def reader_from_environment(environ=None) -> AwsBuildPackageReader | None:
    """Hosted wiring where the hook-up flow exists (its state machine names the region); else None (503)."""
    environ = environ if environ is not None else os.environ
    machine, bucket = environ.get("AIGP_HOOKUP_STATE_MACHINE_ARN"), environ.get("AIGP_BUILD_SOURCE_BUCKET")
    if not machine or not bucket:
        return None
    import boto3  # lazy: importing this module makes no AWS client

    from agentic_harness.shared.aws import sdk_config

    config = sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=2)
    region = machine.split(":")[3]
    return AwsBuildPackageReader(bucket=bucket, **{name: boto3.client(service, region_name=region, config=config) for name, service in (
        ("s3", "s3"), ("kms", "kms"), ("cloudformation", "cloudformation"), ("memory", "bedrock-agentcore-control"))})


def _pin(reader: AwsBuildPackageReader, document: WorkerDocument, pin: Any, name: str) -> dict:
    """A pin of this hook-up's kit: refused unless it sits under hookup-kits/<kit digest>/ (no other prefix is read)."""
    prefix = KIT_PREFIX + str(document.attributes["kit_digest"]).removeprefix("sha256:") + "/"
    if not isinstance(pin, dict) or not all(isinstance(pin.get(item), str) and pin.get(item)
                                            for item in ("bucket", "key", "version_id", "sha256")):
        raise PackageRefused(f"the approved hook-up has no complete pin for {name}")
    if pin["bucket"] != reader.bucket or not pin["key"].startswith(prefix) or ".." in pin["key"]:
        raise PackageRefused(f"the pin for {name} is outside s3://{reader.bucket}/{prefix}")
    return pin


def _read(reader: AwsBuildPackageReader, name: str, pin: dict, expected: str | None) -> tuple[ArtifactEvidence, bytes | None]:
    content = reader.object(pin["bucket"], pin["key"], pin["version_id"])
    fields = {field: pin[field] for field in ("bucket", "key", "version_id", "sha256")}
    if content is None:
        return ArtifactEvidence(name=name, **fields, status="missing", detail="the object version does not exist"), None
    digest = hashlib.sha256(content).hexdigest()
    differs = [what for what, want in (("its pin", pin["sha256"]), ("the signed kit", expected)) if want not in (None, digest)]
    evidence = ArtifactEvidence(name=name, **fields, status="differs" if differs else "verified", size_bytes=len(content),
                                detail=f"sha256 {digest} differs from {' and '.join(differs)}" if differs else "")
    return evidence, None if differs else content


def _check_pins(reader: AwsBuildPackageReader, document: WorkerDocument, *names: str) -> None:
    """Every pin this view reads is checked before the first S3 call."""
    inputs = document.attributes["inputs"]
    artifacts = inputs.get("artifacts")
    if not isinstance(artifacts, dict):
        raise PackageRefused("the approved hook-up names no kit artifacts")
    for name, pin in [*((name, inputs.get(name)) for name in ("kit_envelope", *names)), *artifacts.items()]:
        _pin(reader, document, pin, name)


def _kit(reader: AwsBuildPackageReader, document: WorkerDocument) -> tuple[HookupKit, ArtifactEvidence]:
    """The signed kit payload of the approved envelope pin; its digest must be the record's (prepare verified it)."""
    evidence, content = _read(reader, "kit.envelope.json", _pin(reader, document, document.attributes["inputs"].get("kit_envelope"),
                                                               "kit.envelope.json"), None)
    if content is None:
        raise PackageRefused(f"the kit envelope is {evidence.status}: {evidence.detail}")
    envelope = SignedEnvelope.model_validate(parse_finite_json(content, maximum_bytes=3 * MAX_ARTIFACT_BYTES))
    kit = HookupKit.model_validate(parse_finite_json(base64.b64decode(envelope.payload, validate=True),
                                                     maximum_bytes=MAX_ARTIFACT_BYTES))
    if kit.digest != document.attributes["kit_digest"]:
        raise PackageRefused("the stored kit envelope is not the approved kit")
    return kit, evidence


def _artifacts(reader, document: WorkerDocument, kit: HookupKit) -> dict[str, tuple[ArtifactEvidence, bytes | None]]:
    signed = {item.name: item.digest.removeprefix("sha256:") for item in kit.artifacts}
    pins = document.attributes["inputs"].get("artifacts") or {}
    if not isinstance(pins, dict):
        raise PackageRefused("the approved hook-up names no kit artifacts")
    return {name: _read(reader, name, _pin(reader, document, pin, name), signed.get(name)) for name, pin in sorted(pins.items())}


def _parameters(artifacts, stage: str) -> dict[str, str]:
    """The stage's parameters from the signed kit file (the request's copy is never authority)."""
    content = artifacts.get(f"parameters/{stage}.json", (None, None))[1]
    return {item["ParameterKey"]: item["ParameterValue"] for item in json.loads(content)} if content else {}


def package_view(reader: AwsBuildPackageReader, document: WorkerDocument) -> PackageView:
    """Build the package view after checking the document's pins against S3."""
    _check_pins(reader, document)
    kit, envelope = _kit(reader, document)
    artifacts = _artifacts(reader, document, kit)
    stage = document.attributes["stage"]
    parameters = _parameters(artifacts, stage)
    keys = _keys(reader, document, parameters.get("UseCaseKeyArn"))
    return PackageView(hookup_ref=document.document_ref, use_case_ref=document.attributes["use_case_ref"], stage=stage,
                       kit_digest=kit.digest, package_ref=kit.package_ref, package_digest=kit.package_digest,
                       image_uri=parameters.get("RuntimeImageUri"),
                       artifacts=(envelope, *(item for item, _ in artifacts.values())),
                       keys=keys)


def _keys(reader: AwsBuildPackageReader, document: WorkerDocument, signed: str | None) -> tuple[KeyEvidence, ...]:
    """The key the use case's own stage stack outputs; it must be the one the signed parameters name.

    Before the stage stack exists there is no key to show (empty). A stack whose key differs from the signed kit's
    is refused, never described: the tag conditions alone would admit any use case's key.
    """
    outputs = reader.stack_outputs(_stack(document))
    deployed = (outputs or {}).get("UseCaseKeyArn")
    if not deployed or signed is None:  # no stack yet, or the signed parameters are missing or differ: nothing bound
        return ()
    if deployed != signed:
        raise PackageRefused(f"the stage stack's UseCaseKeyArn {deployed} is not the signed kit's {signed}")
    return (reader.key(deployed),)


def _stack(document: WorkerDocument) -> str:
    return stack_name(document.attributes["use_case_ref"], document.attributes["stage"],
                      int(document.attributes["attempt_seq"]))


def memory_view(reader: AwsBuildPackageReader, document: WorkerDocument) -> MemoryView:
    """Build the Memory view from the stage stack's Memory output."""
    stack_name = _stack(document)
    outputs = reader.stack_outputs(stack_name)
    if outputs is None:
        raise LookupError(f"the stage stack {stack_name} does not exist")
    memory_id = outputs.get("MemoryId")
    if not memory_id:
        raise PackageRefused(f"the stage stack {stack_name} has no MemoryId output")
    memory = reader.memory(memory_id)
    strategies = tuple(MemoryStrategyView(
        strategy_id=item.get("strategyId", ""), name=item.get("name", ""), type=item.get("type", ""),
        status=item.get("status"), namespaces=tuple(item.get("namespaces") or ())) for item in memory.get("strategies") or ())
    return MemoryView(hookup_ref=document.document_ref, stack_name=stack_name, memory_id=memory_id,
                      status=memory.get("status", ""), strategies=strategies)


def strategy_draft(reader: AwsBuildPackageReader, document: WorkerDocument, request: StrategyDraftRequest) -> StrategyDraft:
    """The approved kit's template plus one strategy, checked against the kit's pinned bundle memory rules."""
    if request.type is MemoryStrategyType.CUSTOM:
        raise PackageRefused("a CUSTOM strategy needs a model configuration: add it to the kit by hand")
    if not re.fullmatch(r"/[^\s]*", request.namespaces[0]):
        raise PackageRefused("a namespace starts with / and has no spaces")
    _check_pins(reader, document, "bundle")
    kit, _ = _kit(reader, document)
    inputs = document.attributes["inputs"]
    artifacts = _artifacts(reader, document, kit)
    template_name = inputs.get("template_artifact", "template.json")
    template_bytes = artifacts.get(template_name, (None, None))[1]
    _, bundle_bytes = _read(reader, "bundle.json", _pin(reader, document, inputs.get("bundle"), "bundle.json"), None)
    if template_bytes is None or bundle_bytes is None:
        raise PackageRefused("the signed template or the pinned bundle is missing or differs from its pin")
    template = json.loads(template_bytes)
    memories = [name for name, body in sorted((template.get("Resources") or {}).items())
                if body.get("Type") == "AWS::BedrockAgentCore::Memory"]
    if len(memories) != 1:
        raise PackageRefused(f"the kit template has {len(memories)} Memory resources; the draft needs exactly one")
    (resource,) = memories
    properties = template["Resources"][resource].setdefault("Properties", {})
    current = list(properties.get("MemoryStrategies") or [])
    if any(isinstance(item, dict) and request.name in [(spec or {}).get("Name") for spec in item.values()]
           for item in current):
        raise PackageRefused(f"the kit already has a strategy named {request.name}")
    body: dict[str, Any] = {"Name": request.name, "Namespaces": list(request.namespaces)}
    if request.record_expiry_days is not None:
        body["RecordExpirySpecification"] = {"RecordExpiryDurationDays": request.record_expiry_days}
    entry = {CFN_STRATEGY[request.type]: body}
    properties["MemoryStrategies"] = [*current, entry]
    rules = ControlBundle.model_validate_json(bundle_bytes).memory_rules
    parameters = _parameters(artifacts, document.attributes["stage"])
    (check,) = [item for item in flow.memory_results(template, rules, parameters) if item.rule_id == f"hub:memory:{resource}"]
    return StrategyDraft(resource=resource, entry=entry, memory_strategies=properties["MemoryStrategies"], check=check)


__all__ = [
    "ArtifactEvidence", "AwsBuildPackageReader", "AwsReadError", "KeyEvidence", "MemoryStrategyView", "MemoryView",
    "PackageRefused", "PackageView", "StrategyDraft", "StrategyDraftRequest", "memory_view", "package_view",
    "reader_from_environment", "strategy_draft",
]
