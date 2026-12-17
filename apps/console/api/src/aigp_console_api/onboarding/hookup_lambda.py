"""The hook-up flow's task Lambda: one entry point, one ``step`` per Task state (plan WP EXE-1).

Each step is deterministic and reads its authority from DynamoDB and pinned S3 objects, never
from the execution input: a redrive replays the original input, so an approval in it is ignored.
A refusal raises a named error (``ApprovalExpired``, ``ApprovalMissing``, ``PreflightFailed``,
``LeaseRefused``) that the state machine catches by name.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from pydantic import Field, TypeAdapter

from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.core.control_bundle import ControlBundle
from agentic_harness.core.control_catalog import ControlCatalog
from agentic_harness.governance.policies import GatewayRateLimitPolicy
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment.hookup_kit import (
    REGISTRY_RECORD_IDS,
    HookupKit,
    PlatformFact,
    PlatformFactsReceipt,
)
from aigp_console_api.build_review import IamAnalysisReport, iam_analysis_value
from aigp_console_api.onboarding import hookup_flow as flow
from aigp_console_api.onboarding import leases, model_route, promotion
from aigp_console_api.onboarding.kit_verifier import verify_kit


# An S3 object pinned by bucket, key, version ID and SHA-256.
class S3Pin(ImmutableSchema):
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
    key: str = Field(min_length=1, max_length=1024)
    version_id: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PinnedReader:
    """Read the exact S3 object version and refuse bytes that differ from the pin."""

    def __init__(self, client) -> None:
        self._client = client

    def read(self, pin: Mapping[str, Any]) -> bytes:
        """Read the pinned object version and refuse it unless its SHA-256 matches."""
        parsed = S3Pin.model_validate(pin)
        content = self._client.get_object(Bucket=parsed.bucket, Key=parsed.key, VersionId=parsed.version_id)["Body"].read()
        if hashlib.sha256(content).hexdigest() != parsed.sha256:
            raise flow.PreflightFailed(f"s3://{parsed.bucket}/{parsed.key} differs from its pin")
        return content


@dataclass
class Deps:
    """The stores, readers and clients the hook-up steps use, injected so tests pass fakes."""
    approvals: flow.ApprovalTable
    documents: MutableMapping  # leases and bindings (WorkerDocument), conditional writes
    reader: Any  # PinnedReader or a fake with ``read(pin) -> bytes``
    key_by_artifact_type: Mapping[str, str]
    verifiers: Mapping[str, Any]
    boundary_arn: str
    window_hours: int
    lease_ttl: timedelta
    gateway: Any = None  # bedrock-agentcore-control client for spoke MCP targets
    gateway_id: str = ""
    executions: Any = None  # stepfunctions client: reads the run that holds an orphaned lease
    stacks: Any = None  # cloudformation client: reads that run's stage stack
    region: str = ""
    clock: Clock = field(default_factory=SystemClock)
    iam_analysis: Callable[[], str] = iam_analysis_value
    # (use case, stage) -> its CloudFormation service role (stage_service_roles, S3)
    stage_roles: Mapping[tuple[str, str], StageRole] = field(default_factory=dict)
    cloudcontrol: Any = None  # cloudcontrol client: reads async resource states before a delete
    cloudtrail: Any = None  # cloudtrail client: LookupEvents for the receipt
    knowledge: Any = None  # bedrock-agent-runtime client: the doctor's knowledge-base query
    ingestion: Any = None  # bedrock-agent client: the stage Knowledge Base's ingestion job after the stack
    memory: Any = None  # bedrock-agentcore (data plane) client: the doctor's Memory write and read
    requirements: flow.ResourceRequirements = field(default_factory=flow.BuiltinRequirements)
    registry: Any = None  # AgentRegistryControlPlane: GetRegistryRecord on the stage registries (only APPROVED deploys)
    # stage -> its one Agent Registry id (AgentRegistryControlPlane.stage_registries, by the aigp:stage tag)
    stage_registries: Mapping[str, str] = field(default_factory=dict)
    keys: Any = None  # kms client: ListResourceTags on the kit's use-case key (use_case_key_check)
    use_cases: Any = None  # RecordReader: the approved use-case records (step_use_case_rate_limit, the key rule)
    parameter: Callable[[str], str] | None = None  # "<stack>/<Output>" -> its published SSM value
    sleep: Callable[[float], None] = time.sleep


def _ids(event: Mapping[str, Any]) -> dict[str, str]:
    return {"use_case_ref": event["use_case_ref"], "stage": event["stage"], "kit_digest": event["kit_digest"]}


def _kit(event: Mapping[str, Any], deps: Deps) -> tuple[HookupKit, dict[str, bytes]]:
    inputs = event["inputs"]
    artifacts = {name: deps.reader.read(pin) for name, pin in inputs["artifacts"].items()}
    kit = verify_kit(deps.reader.read(inputs["kit_envelope"]), key_by_artifact_type=deps.key_by_artifact_type,
                     verifiers=deps.verifiers, artifacts=artifacts, pinned_digest=event["kit_digest"])
    return kit, artifacts


TERMINAL_EXECUTION = frozenset({"FAILED", "TIMED_OUT", "ABORTED"})
# hookup-flow.yaml StageServiceRoleArns: CloudFormation names each role <stack>-StageServiceRole-<suffix>, and the
# stack is aigp-[np-]stage-[<use case>-]<stage> (stage-service-role.yaml), so the name carries its stage (the pattern's
# group). The use case and its ResourcePrefix are the role's own tags (S3), never its name. Both are the tag policy's
# stage-service-role rule (resource_rules), which live_state.py also checks on every register read.
_STAGE_RULE = flow.resource_rule("stage-service-role")
_STAGE_ROLE = re.compile(_STAGE_RULE["arn_pattern"])
USE_CASE_TAG, PREFIX_TAG = "aigp:use-case-ref", "aigp:resource-prefix"  # the values the rule's tags carry


@dataclass(frozen=True)
class StageRole:
    """A stage's service role ARN and the resource prefix it may reach."""
    arn: str
    resource_prefix: str  # the role's aigp:resource-prefix: the only names it acts on


def use_case_key_check(kms, use_case_ref: str, record_key_arn: str | None) -> flow.UseCaseKeyCheck:
    """A key is this use case's when its approved use-case record names it (T8.16: the record owns the key, so the
    hub lists only the platform key) and its aigp:use-case-ref tag names the use case. The TaskRole may
    ListResourceTags only on keys tagged as use-case keys (kms-access-matrix use-case-key row TaskRole
    UseCaseKeyTags), so any read failure, a missing client or another use case's tag refuses (fail closed)."""
    def check(arn: str) -> str:
        if not record_key_arn or arn != record_key_arn:
            return f"the approved record of {use_case_ref!r} names the key {record_key_arn!r}"
        if kms is None:
            return "the hook-up task has no KMS client"
        try:
            tags = {item["TagKey"]: item["TagValue"] for item in kms.list_resource_tags(KeyId=arn).get("Tags", ())}
        except Exception as error:  # AccessDenied (not a use-case key), NotFound, throttling: all refuse
            return f"its tags cannot be read: {type(error).__name__}"
        found = tags.get(USE_CASE_TAG)
        return "" if found == use_case_ref else f"its {USE_CASE_TAG} is {found!r}, not {use_case_ref!r}"
    return check


def iam_role_tags(iam) -> Callable[[str], dict[str, str]]:
    """Tags of a role by ARN (iam:ListRoleTags), for ``stage_service_roles``."""
    return lambda arn: {item["Key"]: item["Value"]
                        for item in iam.list_role_tags(RoleName=arn.rsplit("/", 1)[1])["Tags"]}


def stage_service_roles(text: str, tags: Callable[[str], Mapping[str, str]]) -> dict[tuple[str, str], StageRole]:
    """S3: the flow's ``StageServiceRoleArns`` (comma-separated) as (use case, stage) -> role, one role per use case
    and stage: the stage from the role's name, the use case and ResourcePrefix from its tags. A malformed role, a
    missing tag or a repeated (use case, stage) fails, so one use case never deploys with another's role."""
    roles: dict[tuple[str, str], StageRole] = {}
    for arn in filter(None, (item.strip() for item in text.split(","))):
        match = _STAGE_ROLE.fullmatch(arn)
        if match is None:
            raise ValueError(f"{arn} is not a stage service role (aigp-[np-]stage-[<use case>-]<stage>-...)")
        found = tags(arn)
        use_case, prefix = found.get(USE_CASE_TAG), found.get(PREFIX_TAG)
        if not all(found.get(key) for key in _STAGE_RULE["required_tags"]) or (use_case, match[1]) in roles:
            raise ValueError(f"{arn} needs its own {' and '.join(_STAGE_RULE['required_tags'])} tags, one role per "
                             "use case and stage")
        roles[(use_case, match[1])] = StageRole(arn=arn, resource_prefix=prefix)
    return roles


def record_stage_roles(records: Iterable[tuple[str, Iterable[str]]],
                       tags: Callable[[str], Mapping[str, str]]) -> dict[tuple[str, str], StageRole]:
    """S3 from the use-case registry (T8.5): each (use_case_ref, stage_service_role_arns) of an approved record, as
    ``stage_service_roles`` maps them. A role tagged for another use case than the record naming it fails."""
    roles: dict[tuple[str, str], StageRole] = {}
    for use_case_ref, arns in records:
        found = stage_service_roles(",".join(arns), tags)
        if any(use_case != use_case_ref for use_case, _stage in found):
            raise ValueError(f"the {use_case_ref} record names a stage role tagged for another use case")
        roles.update(found)
    return roles


class RecordStageRoles(Mapping):
    """``Deps.stage_roles`` read from the approved records (use_case_registry.RecordReader): re-read with them, and
    with no good read for 120 s the reader holds no record, so the flow passes no role."""

    def __init__(self, records, tags: Callable[[str], Mapping[str, str]]) -> None:
        self._records, self._tags, self._seen, self._roles = records, tags, None, {}

    def _current(self) -> dict[tuple[str, str], StageRole]:
        records = self._records.records()
        if records is not self._seen:
            self._roles = record_stage_roles(((item.use_case.use_case_ref, item.stage_service_role_arns)
                                              for item in records), self._tags)
            self._seen = records
        return self._roles

    def __getitem__(self, key):
        return self._current()[key]

    def __iter__(self):
        return iter(self._current())

    def __len__(self) -> int:
        return len(self._current())


def _record_status(deps: Deps) -> Callable[[str], str]:
    """A Registry record ARN's GetRegistryRecord status (the ARN names its registry); errors propagate."""
    def status(arn: str) -> str:
        if deps.registry is None:
            raise flow.PreflightFailed("registry unreachable: the hook-up flow has no Agent Registry client")
        return str(deps.registry.get_record(arn.split("/record/", 1)[0], arn).get("status") or "")
    return status


def _registry_result(stage: str, registry: Mapping[str, Any], deps: Deps) -> flow.RuleResult:
    """``hub:registry_approved`` on that stage's own registry (preflight blocks on it; the doctor only reports it)."""
    return flow.registry_result(registry.get("deployed") or {}, registry.get("records"),
                                registry_id=deps.stage_registries.get(stage),
                                get_record=deps.registry.get_record if deps.registry is not None else None)


def _stage_role(event, deps: Deps) -> StageRole | None:
    return deps.stage_roles.get((event["use_case_ref"], event["stage"]))


STACK_PREFIX = "aigp-hookup-"  # every stage stack; the test-call role reads only these (np.toml derives it)


def stack_name(use_case_ref: str, stage: str, attempt_seq: int) -> str:
    """Return the CloudFormation stack name for a use case, stage and attempt."""
    return STACK_PREFIX + flow.execution_name(use_case_ref, stage, attempt_seq).rsplit("-", 1)[0]


def _holder_settled(event, deps: Deps) -> Callable[[leases.StageLease], bool] | None:
    """True only when the holder's execution is terminal and its stack is not changing; errors pass through."""
    own_arn = event.get("execution_arn")
    if deps.executions is None or deps.stacks is None or not own_arn:
        return None

    def settled(holder: leases.StageLease) -> bool:
        name = flow.execution_name(holder.use_case_ref, holder.stage, holder.attempt_seq)
        arn = own_arn.rsplit(":", 1)[0] + ":" + name  # the holder ran on this state machine under the naming rule
        if deps.executions.describe_execution(executionArn=arn)["status"] not in TERMINAL_EXECUTION:
            return False
        try:
            found = deps.stacks.describe_stacks(StackName=stack_name(holder.use_case_ref, holder.stage,
                                                                     holder.attempt_seq))["Stacks"]
        except Exception as error:  # botocore ClientError; only "does not exist" is known to be settled
            if "does not exist" in str(error):
                return True
            raise
        status = found[0]["StackStatus"]
        # REVIEW_IN_PROGRESS is a change set that was never executed: nothing is changing.
        return status == "REVIEW_IN_PROGRESS" or not status.endswith("_IN_PROGRESS")

    return settled


def step_lease(event, deps: Deps) -> dict:
    """Take the target lease for this release and attempt."""
    lease = leases.acquire(deps.documents, release_seq=int(event["release_seq"]), attempt_seq=int(event["attempt_seq"]),
                           clock=deps.clock, ttl=deps.lease_ttl, holder_settled=_holder_settled(event, deps),
                           **_ids(event))
    return {"owner_token": lease.owner_token, "lease_until": lease.lease_until.isoformat()}


def step_release(event, deps: Deps) -> dict:
    """Release only the lease this run holds (``owner_token``); another attempt's lease is left alone."""
    current = deps.documents.get(leases.lease_ref(event["use_case_ref"], event["stage"]))
    if current is None:
        return {"released": False}
    lease = leases.StageLease.model_validate(current.attributes)
    if lease.owner_token != event["owner_token"]:
        return {"released": False}
    leases.release(deps.documents, lease)
    return {"released": True}


def step_approval(event, deps: Deps) -> dict:
    """Require a current stage approval and return its sequence and expiry."""
    approval = flow.require_approval(deps.approvals, clock=deps.clock, **_ids(event))
    return {"approval_seq": approval.approval_seq, "not_after": approval.not_after.isoformat()}


def step_park(event, deps: Deps) -> dict:
    """Park the flow's task token until the stage is approved again."""
    flow.park_for_reapproval(deps.approvals, task_token=event["task_token"], **_ids(event))
    return {"parked": True}


def step_preflight(event, deps: Deps) -> dict:
    """Run the preflight rules on the pinned kit, bundle and hub catalog."""
    inputs = event["inputs"]
    kit, artifacts = _kit(event, deps)
    template = json.loads(artifacts[inputs["template_artifact"]])
    declarations = flow.KitDeclarations.model_validate_json(artifacts[inputs["declarations_artifact"]])
    bundle = ControlBundle.model_validate_json(deps.reader.read(inputs["bundle"]))
    hub = ControlCatalog.model_validate_json(deps.reader.read(inputs["hub_catalog"]))
    if hub.bundle_digest != bundle.digest:
        raise flow.PreflightFailed("the hub catalog is bound to another bundle")
    report_pin = inputs.get("iam_report")
    report = IamAnalysisReport.model_validate_json(deps.reader.read(report_pin)) if report_pin else None
    parameters = dict(inputs.get("parameters") or {})
    # The profile the kit was generated with, from its signed kit-manifest.json (absent: no own key is accepted).
    manifest = json.loads(artifacts["kit-manifest.json"]) if "kit-manifest.json" in artifacts else {}
    key_mode = (manifest.get("profile") or {}).get("key_mode")
    record = next((item for item in deps.use_cases.records() if item.use_case.use_case_ref == event["use_case_ref"]),
                  None) if deps.use_cases is not None else None
    use_case_key = use_case_key_check(deps.keys, event["use_case_ref"], record.key_arn if record else None)
    result = flow.preflight(kit=kit, stage=event["stage"], template=template, parameters=parameters, bundle=bundle,
                            hub=hub, declarations=declarations, iam_report=report, iam_analysis=deps.iam_analysis(),
                            boundary_arn=deps.boundary_arn, spoke_cd_steps=tuple(inputs.get("spoke_cd_steps") or ()),
                            key_mode=key_mode, use_case_key=use_case_key)
    # Deploy readiness layer 4: the live preflight (probe_kit.py hookup-request, as aigp-np-live-check) is part of the
    # report whose digest the flow carries; a missing, failing or other-kit preflight refuses the run.
    # The signed kit-manifest.json names the guard rules the template passed; only AIGP's own file is accepted.
    name = flow.execution_name(event["use_case_ref"], event["stage"], int(event["attempt_seq"]))
    stage_stack = stack_name(event["use_case_ref"], event["stage"], int(event["attempt_seq"]))
    stage_role = _stage_role(event, deps)
    if stage_role is None:  # only this use case's role for this stage, never another stage's or use case's
        raise flow.PreflightFailed(f"the hook-up flow has no stage service role for {event['use_case_ref']} "
                                   f"{event['stage']}")
    if parameters.get("ResourcePrefix") != stage_role.resource_prefix:  # S3: the confused-deputy check
        raise flow.PreflightFailed(f"the kit's ResourcePrefix {parameters.get('ResourcePrefix')!r} is not the stage "
                                   f"role's {PREFIX_TAG} {stage_role.resource_prefix!r}")
    role = stage_role.arn
    # What the doctor re-reads after the stack (report-only drift): the deployed digest and its record per artifact.
    registry = {"deployed": flow.registry_deployed(kit, template), "records": inputs.get(REGISTRY_RECORD_IDS)}
    result = flow.PreflightReport(kit_digest=result.kit_digest, stage=result.stage, results=(
        *result.results, flow.guard_rules_result(manifest.get("guard_rules")),
        _registry_result(event["stage"], registry, deps),
        live_preflight_result(inputs, deps, kit_digest=kit.digest, template=template, stack=stage_stack, role=role)))
    if not result.passed:
        failed = [f"{item.rule_id}: {item.reason}" for item in result.results
                  if item.blocking and item.status is not flow.RuleStatus.MET]
        raise flow.PreflightFailed("; ".join(failed)[:4000])
    if inputs.get("current_bundle"):  # D8: a newer hub bundle landed mid-release
        current = ControlBundle.model_validate_json(deps.reader.read(inputs["current_bundle"]))
        current_hub = ControlCatalog.model_validate_json(deps.reader.read(inputs["current_hub_catalog"]))
        if current_hub.bundle_digest != current.digest:
            raise flow.PreflightFailed("the current hub catalog is bound to another bundle")
        if current.digest != bundle.digest:
            drift = flow.preflight(kit=kit, stage=event["stage"], template=template, parameters=parameters,
                                   bundle=current, hub=current_hub, declarations=declarations, iam_report=report,
                                   iam_analysis=deps.iam_analysis(), boundary_arn=deps.boundary_arn,
                                   spoke_cd_steps=tuple(inputs.get("spoke_cd_steps") or ()), key_mode=key_mode,
                                   use_case_key=use_case_key)
            refused = promotion.new_bundle_failures(drift.results)
            if refused:
                raise flow.PreflightFailed(f"bundle version {current.version} refuses this kit: "
                                           + "; ".join(refused)[:3900])
    outputs = set(template.get("Outputs") or {})
    expected = {name: "sha256:" + hashlib.sha256(value.encode()).hexdigest()
                for name, value in parameters.items() if name in outputs}
    template_pin = S3Pin.model_validate(inputs["artifacts"][inputs["template_artifact"]])
    return {"report_digest": result.digest, "expected_fact_digests": expected,
            # DR26: the verified kit's docs pin for Ingest and the doctor (null for a kit without one).
            "docs_manifest": kit.docs_manifest.model_dump(mode="json") if kit.docs_manifest else None,
            "results": [item.model_dump(mode="json") for item in result.results],
            "registry": registry,
            # What the flow's CloudFormation states use; derived here so the ASL holds no naming rule.
            "stack_name": stage_stack,
            "change_set_name": "cs-" + name, "role_arn": role,
            "template_url": f"https://{template_pin.bucket}.s3.{deps.region}.amazonaws.com/{quote(template_pin.key)}"
                            f"?versionId={quote(template_pin.version_id, safe='')}",
            "cfn_parameters": [{"ParameterKey": key, "ParameterValue": value} for key, value in sorted(parameters.items())],
            "stack_tags": flow.stage_stack_tags(use_case_ref=event["use_case_ref"], stage=event["stage"],
                                                parameters=parameters)}


def live_preflight_result(inputs: Mapping[str, Any], deps: Deps, *, kit_digest: str, template: Mapping[str, Any],
                          stack: str, role: str) -> flow.RuleResult:
    """Met only for a passing preflight of this kit and template, run against this stage's stack and role: a
    preflight of the dev stack and role proves nothing about test or prod (probe_kit.py pins one per stage)."""
    def rule(status: flow.RuleStatus, reason: str) -> flow.RuleResult:
        return flow.RuleResult(rule_id="hub:live_preflight", source="hub", status=status, reason=reason)

    pin = inputs.get("live_preflight")
    if not pin:
        return rule(flow.RuleStatus.MISSING,
                    "no live deploy preflight is pinned; probe_kit.py hookup-request runs it before the request")
    record = json.loads(deps.reader.read(pin))
    template_sha256 = "sha256:" + hashlib.sha256(json.dumps(template, sort_keys=True, separators=(",", ":"),
                                                            default=str).encode()).hexdigest()
    wrong = [name for name, ok in (("passed", record.get("passed") is True and not record.get("failures")),
                                   ("kit", record.get("kit_digest") == kit_digest),
                                   ("template", (record.get("subject") or {}).get("template_sha256") == template_sha256),
                                   ("stack", (record.get("subject") or {}).get("stack") == stack),
                                   ("role", (record.get("subject") or {}).get("role") == role))
             if not ok]
    if wrong:
        failures = "; ".join(f"[{item.get('kind')}] {item.get('message')}" for item in record.get("failures") or ())
        return rule(flow.RuleStatus.MISSING,
                    f"the live preflight does not cover this run ({', '.join(wrong)}) {failures}"[:900])
    return rule(flow.RuleStatus.MET, str(record.get("digest", ""))[:900])


def step_change_set(event, deps: Deps) -> dict:
    """Refuse a change set that breaks a change-set rule."""
    results = flow.change_set_results(list(event["change_set"].get("Changes") or []))
    if any(item.status is not flow.RuleStatus.MET for item in results):
        raise flow.PreflightFailed("; ".join(f"{item.rule_id}: {item.reason}" for item in results)[:4000])
    return {"create_time_only": "met"}


# CloudFormation's StatusReason for a change set with nothing to do (same kit, parameters and tags): a no-op, not a
# failure (repost.aws cloudformation-change-set-errors). Any other FAILED reason stays a failure.
NO_CHANGES_REASON = "The submitted information didn't contain changes."


class ChangeSetFailed(RuntimeError):
    """CloudFormation could not create the change set for a reason other than "no changes"."""


def step_change_set_failed(event, deps: Deps) -> dict:
    """A FAILED change set: ``no_changes`` continues to read-back, anything else raises ``ChangeSetFailed``."""
    change_set = event["change_set"]
    reason = str(change_set.get("StatusReason") or "")
    if change_set.get("Status") == "FAILED" and reason.startswith(NO_CHANGES_REASON):
        return {"no_changes": True}
    raise ChangeSetFailed(reason[:4000] or "CloudFormation gave no status reason")


def step_mcp_targets(event, deps: Deps) -> dict:
    """Create the Gateway targets for the use case's approved spoke MCP servers."""
    flow.require_approval(deps.approvals, clock=deps.clock, **_ids(event))  # it writes Gateway targets
    inputs = event["inputs"]
    server_ids = tuple(inputs.get("mcp_server_ids") or ())
    if not server_ids:
        return {"targets": []}
    spoke = ControlCatalog.model_validate_json(deps.reader.read(inputs["spoke_catalog"]))
    targets = flow.spoke_mcp_targets(spoke, spoke_ref=inputs["spoke_ref"], use_case_ref=event["use_case_ref"],
                                     server_ids=server_ids, credential_providers=inputs["credential_providers"],
                                     region=deps.region, record_status=_record_status(deps))
    created = []
    for target in targets:
        response = deps.gateway.create_gateway_target(
            **flow.create_gateway_target_request(deps.gateway_id, target, kit_digest=event["kit_digest"]))
        created.append({"server_id": target.server_id, "target_id": response["targetId"]})
    return {"targets": created}


class RateLimitReadBackFailed(RuntimeError):
    """A Gateway rate limit read back differs from the pinned Control data after the write."""


RATE_LIMITS = TypeAdapter(tuple[GatewayRateLimitPolicy, ...])


def rate_limit_owner_prefix(use_case_ref: str) -> str:
    """The rate-limit ID prefix a use case owns on the shared Gateway; other IDs are never touched."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", use_case_ref).strip("-_") + "."


CLIENT_DIMENSION = "$.context.jwt.client_id"
# T10.7: the one shared per-use-case limit (decision Z6). DimensionKeys are unique per Gateway, so the limit is found by
# its keys and only created under this ID when none exists (the foundation's retained UseCaseRateLimit is adopted).
USE_CASE_DIMENSIONS = (CLIENT_DIMENSION, "targetName")
USE_CASE_RATE_LIMIT_ID = "aigp-use-cases"
RATE_LIMIT_LEASE_SECONDS = 300


def _entry_key(entry: Mapping[str, Any]) -> str:
    """An entry compared by value: AWS may answer a whole-number rate as a float."""
    rates = {kind: [{"rate": float(item["rate"]), "period": item["period"]} for item in entry.get(kind) or ()]
             for kind in ("requests", "tokens", "connections") if entry.get(kind)}
    return json.dumps({"dimensions": dict(entry["dimensions"]), **rates}, sort_keys=True)


def _limit_lease(deps: Deps, ref: str, holder: str) -> None:
    """One writer per shared limit object: a conditional put; an expired lease is replaced on its version (CAS)."""
    from aigp_console_api.contracts import WorkerDocument
    from aigp_console_api.work import put_once

    until = deps.clock.now() + timedelta(seconds=RATE_LIMIT_LEASE_SECONDS)
    wanted = WorkerDocument(document_ref=ref, attributes={"holder": holder, "lease_until": until.isoformat()}, version=1)
    if put_once(deps.documents, ref, wanted):
        return
    current = deps.documents.get(ref)
    if current is not None and datetime.fromisoformat(current.attributes["lease_until"]) > deps.clock.now():
        raise leases.LeaseRefused(f"{ref} is held by {current.attributes['holder']}")
    replace = getattr(deps.documents, "put_if_version", None)
    taken = wanted.model_copy(update={"version": (current.version if current else 0) + 1})
    if current is None or replace is None or not replace(ref, taken, expected_version=current.version):
        raise leases.LeaseRefused(f"{ref} changed while it was being taken; retry")


def _limit_on(deps: Deps, dimension_keys: tuple[str, ...]) -> dict | None:
    """The Gateway's one limit on these keys (unique per Gateway), or None."""
    token = None
    while True:
        page = deps.gateway.list_gateway_rate_limits(gatewayIdentifier=deps.gateway_id,
                                                     **({"nextToken": token} if token else {}))
        found = next((item for item in page.get("rateLimits", ())
                      if tuple(item.get("dimensionKeys") or ()) == dimension_keys), None)
        token = page.get("nextToken")
        if found is not None or not token:
            return found


def converge_entries(deps: Deps, *, dimension_keys: tuple[str, ...], create_id: str, description: str,
                     owned: Callable[[Mapping[str, Any]], bool], own: list[dict], holder: str) -> dict:
    """Merge one writer's entries into the Gateway's one limit on ``dimension_keys`` under a lease: read, keep every
    entry ``owned`` does not claim, add ``own``, write, wait for ACTIVE, read back. Never BatchPut (it replaces all)."""
    ref = "gateway-rate-limit-lease:" + ",".join(dimension_keys)
    _limit_lease(deps, ref, holder)
    try:
        live = _limit_on(deps, dimension_keys)
        before = list(live["entries"]) if live else []
        after = [entry for entry in before if not owned(entry)] + own
        if not after:  # Update needs one entry; no flow holds DeleteGatewayRateLimit (fail closed)
            raise flow.PreflightFailed(f"the last entry of the {dimension_keys} rate limit cannot be removed here")
        rate_limit_id = live["rateLimitId"] if live else create_id
        if live is None:
            deps.gateway.create_gateway_rate_limit(gatewayIdentifier=deps.gateway_id, rateLimitId=create_id,
                                                   description=description, dimensionKeys=list(dimension_keys),
                                                   entries=after)
        elif sorted(map(_entry_key, after)) != sorted(map(_entry_key, before)):
            deps.gateway.update_gateway_rate_limit(gatewayIdentifier=deps.gateway_id, rateLimitId=rate_limit_id,
                                                   entries=after)
        for _ in range(30):  # a change reaches ACTIVE within seconds (the data plane within 30 s)
            read = deps.gateway.get_gateway_rate_limit(gatewayIdentifier=deps.gateway_id, rateLimitId=rate_limit_id)
            if read.get("status") != "ACTIVE":
                deps.sleep(1)
                continue
            if sorted(map(_entry_key, read.get("entries") or ())) != sorted(map(_entry_key, after)):
                raise RateLimitReadBackFailed(f"rate limit {rate_limit_id} differs from the entries just written")
            return {"rate_limit_id": rate_limit_id, "before": before, "after": read["entries"], "status": "ACTIVE"}
        raise RateLimitReadBackFailed(f"rate limit {rate_limit_id} did not reach ACTIVE")
    finally:
        current = deps.documents.get(ref)
        if current is not None and current.attributes.get("holder") == holder:
            deps.documents.pop(ref, None)


def step_rate_limits(event, deps: Deps) -> dict:
    """Merge the pinned Control rate limits' entries into the Gateway's shared limits (CTL-7): the use case owns its
    entries (its client's dimension values), not limit IDs, so a second use case on the same keys gets no 409 (T10.7)."""
    flow.require_approval(deps.approvals, clock=deps.clock, **_ids(event))  # it writes Gateway rate limits
    pin = event["inputs"].get("rate_limits")
    if pin is None:
        return {"rate_limits": []}
    policies = RATE_LIMITS.validate_json(deps.reader.read(pin))
    prefix = rate_limit_owner_prefix(event["use_case_ref"])
    foreign = sorted(item.rate_limit_id for item in policies if not item.rate_limit_id.startswith(prefix))
    if foreign:  # a limit this use case creates carries its own prefix
        raise flow.PreflightFailed(f"rate limits outside {prefix}*: {', '.join(foreign)}"[:4000])
    if len({item.dimension_keys for item in policies}) != len(policies):  # one limit per key set on a Gateway
        raise flow.PreflightFailed("two pinned rate limits share their dimension keys")
    written = []
    for policy in policies:
        own = [entry.as_sdk() for entry in policy.entries]
        claimed = {json.dumps(entry["dimensions"], sort_keys=True) for entry in own}
        converge_entries(deps, dimension_keys=policy.dimension_keys, create_id=policy.rate_limit_id,
                         description=policy.description, own=own, holder=f"{event['use_case_ref']}:{event['stage']}",
                         owned=lambda entry, claimed=claimed: json.dumps(entry["dimensions"], sort_keys=True) in claimed)
        written.append(policy.ref)
    return {"rate_limits": written}


def step_use_case_rate_limit(event, deps: Deps) -> dict:
    """Apply one use case's approved record to the shared per-use-case limit (T10.7, decision Z6): the record owns its
    requests per minute; its entry is its client on each target. A record without a value removes its entry. The
    record and the client are read here, never from the event; the event only names the use case."""
    record = next((item for item in deps.use_cases.records() if item.use_case.id == event["use_case_id"]), None)
    if record is None:
        raise flow.PreflightFailed(f"no approved use-case record {event['use_case_id']!r}")
    use_case = record.use_case
    if use_case.gateway_client_from_ssm is None:
        raise flow.PreflightFailed(f"{use_case.id} names no Gateway client (gateway_client_from_ssm)")
    client_id = deps.parameter(use_case.gateway_client_from_ssm)
    own = [] if use_case.gateway_requests_per_minute is None else [
        {"dimensions": {CLIENT_DIMENSION: client_id, "targetName": "*"},
         "requests": [{"rate": use_case.gateway_requests_per_minute, "period": "minute"}]}]
    result = converge_entries(deps, dimension_keys=USE_CASE_DIMENSIONS, create_id=USE_CASE_RATE_LIMIT_ID,
                              description="AIGP per-use-case throttle per client and target (throttling only; fails open).",
                              owned=lambda entry: entry["dimensions"].get(CLIENT_DIMENSION) == client_id, own=own,
                              holder=use_case.use_case_ref)
    return {**result, "use_case_ref": use_case.use_case_ref, "record_version": record.version,
            "approved_by": record.approved_by}


def step_read_back(event, deps: Deps) -> dict:
    """Record the stack outputs as a platform facts receipt and read the binding back."""
    flow.require_approval(deps.approvals, clock=deps.clock, **_ids(event))  # it flips the binding
    stacks = (event.get("stack") or {}).get("Stacks") or [{}]
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stacks[0].get("Outputs") or []}
    flow.create_quarantined_binding(deps.documents, use_case_ref=event["use_case_ref"], stage=event["stage"],
                                    client_ref=outputs.get("GatewayClientRef", event["use_case_ref"]))
    receipt = PlatformFactsReceipt(
        receipt_id=f"{event['use_case_ref']}:{event['stage']}:{event['attempt_seq']}", kit_digest=event["kit_digest"],
        stage=event["stage"], account_id=event["account_id"], region=deps.region, release_seq=int(event["release_seq"]),
        attempt_seq=int(event["attempt_seq"]), client_config_version=int(event.get("client_config_version", 1)),
        facts=tuple(PlatformFact(name=name, value=value) for name, value in sorted(outputs.items())),
        observed_at=deps.clock.now())
    verified = flow.read_back(receipt, use_case_ref=event["use_case_ref"],
                              expected_fact_digests=event.get("expected_fact_digests") or {}, documents=deps.documents)
    return {"receipt_digest": verified.digest, "binding_state": verified.binding_state.value}


# --- after the stack: guarded cleanup, failure receipt, doctor (deploy-readiness track C) ----------------------

PAGES_MAX = 10  # bounded reads: 10 pages of stack events, resources or CloudTrail events per step


def _receipt(event, deps: Deps, section: str, value: Any) -> None:
    flow.record_receipt(deps.documents, use_case_ref=event["use_case_ref"], stage=event["stage"],
                        attempt_seq=int(event["attempt_seq"]), kit_digest=event["kit_digest"], section=section,
                        value=value)


def _receipt_section(event, deps: Deps, section: str) -> dict:
    receipt = deps.documents.get(flow.receipt_ref(event["use_case_ref"], event["stage"], int(event["attempt_seq"])))
    return dict((receipt.attributes if receipt else {}).get(section) or {})


def _pages(call, key: str, **kwargs) -> tuple[list, bool]:
    """Up to PAGES_MAX pages of ``call``; True when more pages were left unread."""
    items, token = [], None
    for _ in range(PAGES_MAX):
        page = call(**kwargs, **({"NextToken": token} if token else {}))
        items += page.get(key) or []
        token = page.get("NextToken")
        if not token:
            return items, False
    return items, True


def _own_stack(event, deps: Deps) -> tuple[str, dict | None]:
    """This hook-up's stack by the naming rule (never a name from the input); None when it does not exist."""
    name = stack_name(event["use_case_ref"], event["stage"], int(event["attempt_seq"]))
    try:
        return name, deps.stacks.describe_stacks(StackName=name)["Stacks"][0]
    except Exception as error:  # botocore ClientError; only "does not exist" means gone
        if "does not exist" in str(error):
            return name, None
        raise


def _pending_async(stack_id: str, deps: Deps) -> tuple[str, ...]:
    """Resources still in a state in which CloudFormation's delete is refused (GatewayTarget CREATING, ...)."""
    resources, _ = _pages(deps.stacks.list_stack_resources, "StackResourceSummaries", StackName=stack_id)
    pending = []
    for item in resources:
        spec = deps.requirements.async_states(item["ResourceType"])
        if spec is None or not item.get("PhysicalResourceId") or item.get("ResourceStatus") == "DELETE_COMPLETE":
            continue
        try:
            described = deps.cloudcontrol.get_resource(TypeName=item["ResourceType"],
                                                       Identifier=item["PhysicalResourceId"])
        except Exception as error:
            if flow.error_code(error) == "ResourceNotFoundException":
                continue
            raise
        state = json.loads(described["ResourceDescription"]["Properties"]).get(spec[0])
        if state in spec[1]:
            pending.append(f"{item['LogicalResourceId']}:{state}")
    return tuple(sorted(pending))


def step_cleanup(event, deps: Deps) -> dict:
    """Next cleanup action for this hook-up's failed stack; the ASL deletes, waits and polls (bounded)."""
    flow.require_approval(deps.approvals, clock=deps.clock, **_ids(event))  # digest-approved: it can lead to a delete
    name, stack = _own_stack(event, deps)
    pending = _pending_async(stack["StackId"], deps) if stack and stack["StackStatus"] in flow.CLEANUP_STATES else ()
    decision = flow.cleanup_decision(stack, expected_name=name, pending=pending)
    stage_role = _stage_role(event, deps)
    if decision.action == "delete" and stage_role is None:  # delete only as this use case's stage role
        raise flow.CleanupRefused(f"the hook-up flow has no stage service role for {event['use_case_ref']} "
                                  f"{event['stage']}")
    # A "gone" decision has no stack ID; keep the one an earlier poll saw, so Diagnose reads the deleted stack's
    # events by ID (by name, a deleted stack "does not exist": attempt 6 reported stack_failures 0).
    previous = _receipt_section(event, deps, "cleanup").get("stack_id") or ""
    _receipt(event, deps, "cleanup", {**decision.model_dump(mode="json"), "stack_id": decision.stack_id or previous,
                                      "polls": int(event.get("polls") or 0),
                                      "observed_at": deps.clock.now().isoformat()})
    return {**decision.model_dump(mode="json"), "role_arn": stage_role.arn if stage_role else ""}


def step_diagnose(event, deps: Deps) -> dict:
    """The failure, the stack's failed resource events and the stage role's CloudTrail errors, into the receipt."""
    started = datetime.fromisoformat(str(event["started_at"]).replace("Z", "+00:00"))
    ended = deps.clock.now()
    stack_id = _receipt_section(event, deps, "cleanup").get("stack_id") or \
        stack_name(event["use_case_ref"], event["stage"], int(event["attempt_seq"]))
    failure = event.get("failure") or {}
    _receipt(event, deps, "failure", {"error": failure.get("Error"), "cause": str(failure.get("Cause") or "")[:2000]})
    try:
        events, _ = _pages(deps.stacks.describe_stack_events, "StackEvents", StackName=stack_id)
    except Exception as error:
        if "does not exist" not in str(error):
            raise
        events = []  # no stack was made (a failure before the change set)
    events = [item for item in events if _aware(item["Timestamp"]) >= started]
    _receipt(event, deps, "stack_failures", flow.stack_failures(events))
    trail, truncated = _pages(deps.cloudtrail.lookup_events, "Events", StartTime=started, EndTime=ended, MaxResults=50,
                              LookupAttributes=[{"AttributeKey": "Username", "AttributeValue": "AWSCloudFormation"}])
    role = (_stage_role(event, deps) or StageRole(arn="", resource_prefix="")).arn
    errors = flow.role_errors(trail, role_arn=role, resource_types={item["ResourceType"] for item in events},
                              requirements=deps.requirements)
    # LookupEvents lags delivery by up to about 15 minutes: an empty list here is not "no errors".
    _receipt(event, deps, "cloudtrail", {"role_arn": role, "window": [started.isoformat(), ended.isoformat()],
                                         "truncated": truncated, "errors": errors})
    return {"stack_failures": len(flow.stack_failures(events)), "cloudtrail_errors": len(errors)}


def _knowledge_base(outputs: Mapping[str, str]) -> dict[str, str]:
    return {"knowledgeBaseId": outputs["KnowledgeBaseId"], "dataSourceId": outputs["KnowledgeBaseSourceId"]}


def ingestion_token(event: Mapping[str, Any]) -> str:
    """One StartIngestionJob idempotency token per attempt (33 to 256 characters, letters, digits and dashes)."""
    raw = f"aigp-hookup-{event['use_case_ref']}-{event['stage']}-{int(event['attempt_seq'])}-{event['kit_digest']}"
    return re.sub(r"[^A-Za-z0-9]+", "-", raw).strip("-")[:256]


def _index_inputs(ids: Mapping[str, str], stack: Mapping[str, Any], docs: Mapping[str, Any] | None) -> dict:
    """What decides what the stage Knowledge Base indexes: the KB and data source, the stack revision (a no-change
    change set leaves LastUpdatedTime alone) and the kit's docs manifest digest."""
    updated = stack.get("LastUpdatedTime") or stack.get("CreationTime") or ""
    return {**ids, "stack_id": stack.get("StackId", ""), "stack_updated": str(updated),
            "docs_manifest_digest": (docs or {}).get("digest")}


def step_ingest(event, deps: Deps) -> dict:
    """After read-back: sync the stage Knowledge Base from the Build-published documents (one job per attempt).

    The stack creates or replaces the Knowledge Base empty and a new kit can change what it reads, so the flow,
    which alone knows when each stage's stack is done, starts the job. ``IngestionPending`` makes the ASL retry
    this state (bounded) until the job ends; the job id is kept in the receipt so a retry reads, never restarts.
    DR26: the stage's last successful ingestion is recorded with the kit's docs manifest digest; the job is
    skipped only when the KB, its data source, the stack revision and that digest are all unchanged, so a docs-only
    kit (no-change change set) still ingests, and a removed document leaves the index (an S3 sync drops it).
    """
    _name, stack = _own_stack(event, deps)
    outputs = {item["OutputKey"]: item["OutputValue"] for item in (stack or {}).get("Outputs") or ()}
    ids, started = _knowledge_base(outputs), _receipt_section(event, deps, "ingestion")
    inputs = _index_inputs(ids, stack or {}, event.get("docs_manifest"))
    if started.get("ingestion_job_id"):
        job = deps.ingestion.get_ingestion_job(**ids, ingestionJobId=started["ingestion_job_id"])["ingestionJob"]
    else:
        last = deps.documents.get(flow.ingested_ref(event["use_case_ref"], event["stage"]))
        recorded = dict(last.attributes) if last is not None else {}
        if inputs["docs_manifest_digest"] and {key: recorded.get(key) for key in inputs} == inputs:
            result = {"skipped": True, "ingestion_job_id": recorded.get("ingestion_job_id", ""),
                      "docs_manifest_digest": inputs["docs_manifest_digest"]}
            _receipt(event, deps, "ingestion", result)
            return result
        job = deps.ingestion.start_ingestion_job(**ids, clientToken=ingestion_token(event),
                                                 description="AIGP hook-up flow, after the stage stack")["ingestionJob"]
    try:
        result = flow.ingestion_result(job)
    except flow.IngestionPending:
        _receipt(event, deps, "ingestion", {"ingestion_job_id": job["ingestionJobId"], "status": job["status"]})
        raise
    except flow.IngestionFailed as error:
        _receipt(event, deps, "ingestion", {"ingestion_job_id": job["ingestionJobId"], "status": job["status"],
                                            "failure": str(error)[:flow.RECEIPT_TEXT_MAX]})
        raise
    result = {**result, "docs_manifest_digest": inputs["docs_manifest_digest"]}
    _receipt(event, deps, "ingestion", result)
    flow.record_ingested(deps.documents, use_case_ref=event["use_case_ref"], stage=event["stage"], attributes={
        **inputs, "ingestion_job_id": result["ingestion_job_id"], "kit_digest": event["kit_digest"],
        "attempt_seq": int(event["attempt_seq"])})
    return result


def _aware(value) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


DOCTOR_ACTOR = "aigp-hookup-doctor"


def doctor_probes(deps: Deps, session_id: str = "aigp-hookup-doctor",
                  docs: Mapping[str, Any] | None = None) -> dict[str, Callable[[Mapping[str, str]], str]]:
    """One call per dependency the flow's own role can make; the others say why they are unknown."""

    def agent(outputs):
        runtime_id = outputs["RuntimeArn"].rsplit("/", 1)[-1]
        status = deps.gateway.get_agent_runtime(agentRuntimeId=runtime_id)["status"]
        if status != "READY":
            raise flow.DoctorFailed(f"runtime {runtime_id} is {status}")
        raise flow.ProbeUnavailable("runtime READY; InvokeAgentRuntime needs a Console user token the flow does "
                                    "not hold (np_acceptance.py try-agent makes the call)")

    def memory(outputs):
        status = deps.gateway.get_memory(memoryId=outputs["MemoryId"])["memory"]["status"]
        if status != "ACTIVE":
            raise flow.DoctorFailed(f"memory {outputs['MemoryId']} is {status}")
        marker = f"{session_id} {deps.clock.now().isoformat()}"
        ids = {"memoryId": outputs["MemoryId"], "actorId": DOCTOR_ACTOR, "sessionId": session_id}
        event_id = deps.memory.create_event(**ids, eventTimestamp=deps.clock.now(),
                                            payload=[{"blob": marker}])["event"]["eventId"]
        try:
            read = deps.memory.get_event(**ids, eventId=event_id)["event"]
        finally:
            deps.memory.delete_event(**ids, eventId=event_id)  # the doctor leaves no data in the use case's Memory
        if [item.get("blob") for item in read.get("payload") or ()] != [marker]:
            raise flow.DoctorFailed(f"memory {outputs['MemoryId']} read back a different event")
        return f"memory ACTIVE; event {event_id} written, read back and deleted"

    def knowledge_base(outputs):
        # An answer over an empty Knowledge Base is not a pass: the latest ingestion job must have indexed documents.
        jobs = deps.ingestion.list_ingestion_jobs(**_knowledge_base(outputs), maxResults=1,
                                                  sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"})
        latest = (jobs.get("ingestionJobSummaries") or [None])[0]
        if latest is None:
            raise flow.DoctorFailed(f"knowledge base {outputs['KnowledgeBaseId']} has never had an ingestion job")
        try:
            job = flow.ingestion_result(latest)
        except (flow.IngestionPending, flow.IngestionFailed) as error:
            raise flow.DoctorFailed(str(error)) from error
        found = deps.knowledge.retrieve(knowledgeBaseId=outputs["KnowledgeBaseId"],
                                        retrievalQuery={"text": "AIGP hook-up doctor"},
                                        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 1}})
        count = len(found.get("retrievalResults") or [])
        if not count:
            raise flow.DoctorFailed(f"knowledge base {outputs['KnowledgeBaseId']} answered with no result")
        detail = (f"ingestion job {job['ingestion_job_id']} COMPLETE, {job['documents_scanned']} document(s) scanned; "
                  f"retrieve answered with {count} result(s)")
        if not docs:
            return detail + "; the kit pins no docs manifest, indexed count not checked"
        # DR26: the index holds exactly the manifest's documents (a removed one gone, none missing).
        listed, more = _pages(lambda **page: _documents_page(deps, outputs, page), "documentDetails")
        indexed = sum(1 for item in listed if item.get("status") == "INDEXED")
        if more or indexed != docs["documents"]:
            raise flow.DoctorFailed(f"knowledge base {outputs['KnowledgeBaseId']} indexes {indexed}"
                                    f"{'+' if more else ''} document(s); the kit's docs manifest lists "
                                    f"{docs['documents']}")
        return detail + f"; {indexed} document(s) indexed, as the docs manifest lists"

    def model(outputs):
        for key in ("PrimaryModelTargetId", "SecondaryModelTargetId"):
            if key in outputs:
                status = deps.gateway.get_gateway_target(gatewayIdentifier=deps.gateway_id,
                                                         targetId=outputs[key])["status"]
                if status != "READY":
                    raise flow.DoctorFailed(f"{key} {outputs[key]} is {status}")
        raise flow.ProbeUnavailable("model targets READY; the model call needs a Gateway token the flow does not "
                                    "hold (np_acceptance.py try-agent calls the model through the Gateway)")

    return {"agent": agent, "memory": memory, "knowledge-base": knowledge_base, "model": model}


def _documents_page(deps: Deps, outputs: Mapping[str, str], page: Mapping[str, str]) -> dict:
    """ListKnowledgeBaseDocuments in the shape _pages reads (it pages on ``NextToken``; the API names it nextToken)."""
    token = {"nextToken": page["NextToken"]} if page.get("NextToken") else {}
    found = deps.ingestion.list_knowledge_base_documents(**_knowledge_base(outputs), maxResults=1000, **token)
    return {"documentDetails": found.get("documentDetails") or [], "NextToken": found.get("nextToken")}


def step_doctor(event, deps: Deps) -> dict:
    """End of a successful create or update: stack status, then one call per dependency (typed, in the receipt)."""
    _name, stack = _own_stack(event, deps)
    session_id = f"aigp-hookup-doctor-{event['stage']}-{int(event['attempt_seq'])}"
    report = flow.doctor(stack or {}, doctor_probes(deps, session_id, event.get("docs_manifest")))
    # Report-only drift: Execution artifacts whose registry record is no longer APPROVED for the deployed digest.
    registry = _registry_result(event["stage"], event.get("registry") or {}, deps)
    _receipt(event, deps, "doctor", {**report.model_dump(mode="json"), "observed_at": deps.clock.now().isoformat(),
                                     "registry_unapproved": registry.reason if registry.status is not flow.RuleStatus.MET
                                     else ""})
    if report.status == "failed":
        raise flow.DoctorFailed("; ".join(f"{check.name}: {check.error_code or ''} {check.detail}".strip()
                                          for check in report.checks if check.status == "failed")[:4000])
    return {"status": report.status}


STEPS: Mapping[str, Callable[[Mapping[str, Any], Deps], dict]] = {
    "lease": step_lease, "approval": step_approval, "park": step_park, "preflight": step_preflight,
    "change_set": step_change_set, "change_set_failed": step_change_set_failed, "mcp_targets": step_mcp_targets, "rate_limits": step_rate_limits, "read_back": step_read_back,
    "ingest": step_ingest,
    "release": step_release, "cleanup": step_cleanup, "diagnose": step_diagnose, "doctor": step_doctor,
    **model_route.HOOKUP_STEPS,  # T10.12: the Control model route's Gateway target
}


def dispatch(event: Mapping[str, Any], deps: Deps) -> dict:
    """Run the step the event names; an unknown step raises ValueError."""
    step = STEPS.get(event.get("step", ""))
    if step is None:
        raise ValueError(f"unknown hook-up step {event.get('step')!r}")
    return step(event, deps)


class KmsSignatureVerifier:
    """The ``SignatureVerifier`` port on KMS ``Verify`` (DIGEST of the DSSE pre-authentication bytes)."""

    def __init__(self, client) -> None:
        self._client = client

    def verify(self, payload: bytes, *, signature: bytes, key_id: str, algorithm: str) -> None:
        """Verify a KMS signature over the payload's SHA-256 with the named key; raise ValueError otherwise."""
        result = self._client.verify(KeyId=key_id, Message=hashlib.sha256(payload).digest(), MessageType="DIGEST",
                                     Signature=signature, SigningAlgorithm=algorithm)
        if not result.get("SignatureValid") or result.get("KeyId") != key_id:
            raise ValueError("KMS did not verify the kit signature")


def head_switches(environ=None) -> dict[str, Any]:
    """T10.4: the window and IamAnalysis from the verified hub head's edition, never this Lambda's env; a head
    without either raises EditionValueUnset (fail closed), an IamAnalysis other than report blocks."""
    from aigp_console_api.build_review import iam_analysis_value
    from aigp_console_api.control_bundles import hub_edition_value
    from aigp_console_api.onboarding.workflow_windows import head_window_hours, stage_window_hours

    environ = os.environ if environ is None else environ
    window_hours = stage_window_hours(head_window_hours(environ))
    iam_analysis = iam_analysis_value(hub_edition_value("IamAnalysis", environ))
    return {"window_hours": window_hours, "iam_analysis": lambda: iam_analysis}


def deps_from_environment(environ=None) -> Deps:  # pragma: no cover - AWS wiring, exercised in the live rung
    """Build Deps from the Lambda environment (boto3 imported lazily)."""
    from types import SimpleNamespace

    import boto3

    from agentic_harness.control_plane.registry.providers.aws.control import (
        AgentRegistryControlPlane,
    )
    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.contracts import WorkerDocument
    from aigp_console_api.providers.aws.state import DynamoModelMap
    from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

    environ = os.environ if environ is None else environ
    config = sdk_config(connect_timeout=2, read_timeout=10, total_max_attempts=2)
    region = environ["AWS_REGION"]
    dynamodb = boto3.resource("dynamodb", region_name=region, config=config)
    kms = boto3.client("kms", region_name=region, config=config)
    kit_key = environ["AIGP_HOOKUP_KIT_KEY_ARN"]
    registry = AgentRegistryControlPlane(region, client_factory=lambda service, name: boto3.client(
        service, region_name=name, config=config))
    records = RecordReader(SimpleNamespace(use_cases=DynamoModelMap(
        dynamodb.Table(environ["AIGP_HOOKUP_CONSOLE_STATE_TABLE"]), kind="use_cases", model=UseCaseRecord)))

    return Deps(
        approvals=flow.ApprovalTable(dynamodb.Table(environ["AIGP_HOOKUP_APPROVAL_TABLE"])),
        documents=DynamoModelMap(dynamodb.Table(environ["AIGP_HOOKUP_STATE_TABLE"]), kind="worker-documents",
                                 model=WorkerDocument),
        reader=PinnedReader(boto3.client("s3", region_name=region, config=config)),
        key_by_artifact_type=json.loads(environ["AIGP_HOOKUP_KEYS_BY_ARTIFACT_TYPE"]),
        verifiers={kit_key: KmsSignatureVerifier(kms)},
        boundary_arn=environ["AIGP_CONTROL_PERMISSIONS_BOUNDARY_ARN"],
        **head_switches(environ),
        # T9.1: the state machine's own TimeoutSeconds (hookup-flow.yaml Flow mapping); the reconciler frees it earlier
        lease_ttl=timedelta(seconds=int(environ["AIGP_HOOKUP_EXECUTION_TIMEOUT_SECONDS"])),
        gateway=boto3.client("bedrock-agentcore-control", region_name=region, config=config),
        gateway_id=environ.get("AIGP_GATEWAY_ID", ""),
        executions=boto3.client("stepfunctions", region_name=region, config=config),
        stacks=boto3.client("cloudformation", region_name=region, config=config),
        region=region,
        stage_roles=RecordStageRoles(records, iam_role_tags(boto3.client("iam", config=config))),
        use_cases=records,
        cloudcontrol=boto3.client("cloudcontrol", region_name=region, config=config),
        cloudtrail=boto3.client("cloudtrail", region_name=region, config=config),
        knowledge=boto3.client("bedrock-agent-runtime", region_name=region, config=config),
        ingestion=boto3.client("bedrock-agent", region_name=region, config=config),
        memory=boto3.client("bedrock-agentcore", region_name=region, config=config),
        registry=registry,
        stage_registries=registry.stage_registries(environ.get("AIGP_HOOKUP_STAGE_REGISTRIES", "")),
        keys=kms,
    )


def handler(event, _context):  # pragma: no cover - thin Lambda entry point
    """Lambda entry point: dispatch with Deps from the environment."""
    return dispatch(event, deps_from_environment())


def rate_limit_deps(environ=None) -> Deps:  # pragma: no cover - AWS wiring, exercised in the live rung
    """The RateLimitFunction's wiring: the TaskRole, but only the clients the record step uses."""
    from types import SimpleNamespace

    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.contracts import WorkerDocument
    from aigp_console_api.providers.aws.state import DynamoModelMap
    from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

    environ = os.environ if environ is None else environ
    config = sdk_config(connect_timeout=2, read_timeout=10, total_max_attempts=2)
    region, prefix = environ["AWS_REGION"], environ["AIGP_OUTPUT_PARAMETER_PREFIX"]
    dynamodb, ssm = boto3.resource("dynamodb", region_name=region, config=config), boto3.client("ssm", region_name=region, config=config)
    return Deps(
        approvals=None, reader=None, key_by_artifact_type={}, verifiers={}, boundary_arn="", window_hours=0,
        lease_ttl=timedelta(0),
        documents=DynamoModelMap(dynamodb.Table(environ["AIGP_HOOKUP_STATE_TABLE"]), kind="worker-documents",
                                 model=WorkerDocument),
        gateway=boto3.client("bedrock-agentcore-control", region_name=region, config=config),
        gateway_id=environ["AIGP_GATEWAY_ID"], region=region,
        use_cases=RecordReader(SimpleNamespace(use_cases=DynamoModelMap(
            dynamodb.Table(environ["AIGP_HOOKUP_CONSOLE_STATE_TABLE"]), kind="use_cases", model=UseCaseRecord))),
        parameter=lambda name: ssm.get_parameter(Name=prefix + name)["Parameter"]["Value"],
    )


def rate_limit_handler(event, _context):  # pragma: no cover - thin Lambda entry point
    """RateLimitFunction: only the record step, so its invoker cannot reach any hook-up step (T10.7)."""
    return step_use_case_rate_limit({"use_case_id": str(event["use_case_id"])}, rate_limit_deps())


COMPLETE_STACK = frozenset({"CREATE_COMPLETE", "UPDATE_COMPLETE"})


def test_call(event: Mapping[str, Any], records, describe: Callable[..., Mapping[str, Any]]) -> dict[str, Any]:
    """The hook-up test call (hookup-test-call.yaml, T8.1): the stage must be one of the use case's approved record
    (its stage service roles name the stages), and the stack the flow named for it (``stack_name``) must be complete.
    No approved record, or no good registry read for 120 s (use_case_registry.RecordReader), refuses."""
    use_case_ref, stage = event.get("use_case_ref"), event.get("stage")
    record = next((item for item in records.records() if item.use_case.use_case_ref == use_case_ref), None)
    stages = {match[1] for arn in (record.stage_service_role_arns if record else ())
              if (match := _STAGE_ROLE.fullmatch(arn))}
    if stage not in stages:
        raise ValueError(f"no approved use-case record gives {use_case_ref} a stage {stage}")
    name = stack_name(use_case_ref, stage, 1)
    stack = describe(StackName=name)["Stacks"][0]
    if stack["StackStatus"] not in COMPLETE_STACK:
        raise ValueError(f"stage stack {name} is {stack['StackStatus']}")
    return {"passed": True, "stack": name, "status": stack["StackStatus"], "kit_digest": event.get("kit_digest"),
            "record_version": record.version}


_TEST_CALL: dict[str, Any] = {}  # one reader per warm Lambda, so its 45 s cache and 120 s refusal hold across calls


def test_call_handler(event, _context):  # pragma: no cover - thin Lambda entry point
    if not _TEST_CALL:
        from types import SimpleNamespace

        import boto3

        from agentic_harness.shared.aws import sdk_config
        from aigp_console_api.providers.aws.state import DynamoModelMap
        from aigp_console_api.use_case_registry import RecordReader, UseCaseRecord

        config = sdk_config(connect_timeout=2, read_timeout=10, total_max_attempts=2)
        table = boto3.resource("dynamodb", config=config).Table(os.environ["AIGP_HOOKUP_CONSOLE_STATE_TABLE"])
        _TEST_CALL.update(records=RecordReader(SimpleNamespace(use_cases=DynamoModelMap(
            table, kind="use_cases", model=UseCaseRecord))),
            describe=boto3.client("cloudformation", config=config).describe_stacks)
    return test_call(event, _TEST_CALL["records"], _TEST_CALL["describe"])


__all__ = ["STEPS", "Deps", "doctor_probes", "KmsSignatureVerifier", "PinnedReader", "RateLimitReadBackFailed", "S3Pin", "dispatch",
           "handler", "head_switches", "test_call", "test_call_handler", "converge_entries", "rate_limit_handler", "step_use_case_rate_limit", "ingestion_token", "rate_limit_owner_prefix", "stack_name", "stage_service_roles", "record_stage_roles", "RecordStageRoles", "StageRole", "iam_role_tags",
           "use_case_key_check"]
