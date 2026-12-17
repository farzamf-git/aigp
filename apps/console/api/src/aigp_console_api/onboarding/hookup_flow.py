"""The per-stage hook-up flow's deterministic steps (plan WP EXE-1, rules G10 and G17).

Step Functions (``apps/console/infra/templates/hookup-flow.yaml``) sequences the flow: lease,
read-only preflight, approval read, change set, approval read, execute, approval read, read
back, test call. This module is what its task Lambda runs. Each mutating state is preceded by
:func:`require_approval`, which reads the signed stage approval from DynamoDB and never from
the execution input (a redrive replays the original input). The flow uses its own role; the
approver's token only records the approval, so no window value sets a token lifetime.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import quote

from pydantic import Field, model_validator

from agentic_harness.core.clock import Clock
from agentic_harness.core.control_bundle import (
    ControlBundle,
    KeysStorageRules,
    MemoryRules,
    MemoryStrategyType,
)
from agentic_harness.core.control_catalog import (
    CatalogLevel,
    CiCdBaseline,
    ControlCatalog,
)
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment.hookup_kit import (
    BindingState,
    HookupKit,
    PlatformFactsReceipt,
    RegistryRecordRef,
    registry_artifacts,
)
from aigp_console_api.build_review import IamAnalysisReport, RuleResult, RuleStatus, iam_results
from aigp_console_api.contracts import WorkerDocument
from aigp_console_api.demo_mode import separation_of_duties_waiver
from aigp_console_api.onboarding.promotion import StageEvidence, covers_cd_stages
from aigp_console_api.work import put_once

# The steps the flow's state machine implements, in order. A resolved CD step list may only name these.
FLOW_STEPS = ("preflight", "apply", "read_back", "test_call")
EXECUTION_NAME_MAX = 80  # Step Functions limit; names are not reusable for 90 days
_DIGEST = r"^sha256:[0-9a-f]{64}$"
_REF = Field(min_length=1, max_length=512)


class ApprovalMissing(RuntimeError):
    """No approval exists for this use case, stage and kit digest."""


class ApprovalExpired(RuntimeError):
    """The stage window passed ``not_after``; the flow waits for a re-approval of the same digest."""


class PreflightFailed(RuntimeError):
    """A blocking preflight rule is missing or unknown; nothing was written."""


# --- the one stage window: approvals ------------------------------------------------------------


class StageApproval(ImmutableSchema):
    """The signed approval of one kit digest for one stage; the window runs to ``not_after``."""

    use_case_ref: str = _REF
    stage: str = Field(min_length=1, max_length=64)
    kit_digest: str = Field(pattern=_DIGEST)
    approved_by: str = _REF
    prepared_by: str = _REF
    approved_at: datetime
    not_after: datetime
    approval_seq: int = Field(default=1, ge=1)
    task_token: str | None = Field(default=None, min_length=1, max_length=1024)
    # EXE-4 (D2): a promotion binds the finished run of the stage before; None on the first stage.
    promoted_from: StageEvidence | None = None
    # "off (demo)": hardening.toml turned separation of duties off and the preparer approved (owner 2026-12-12).
    separation_of_duties: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _check(self) -> StageApproval:
        if self.approved_by == self.prepared_by and self.separation_of_duties is None:
            raise ValueError("the approver may not be the preparer")
        if self.not_after <= self.approved_at:
            raise ValueError("not_after must follow approved_at")
        return self


class ApprovalTable:
    """Approvals keyed ``(use case, stage, kit digest)`` in DynamoDB; writes are conditional."""

    def __init__(self, table) -> None:
        self._table = table  # a boto3 DynamoDB Table resource or a fake with the same three calls

    @staticmethod
    def key(use_case_ref: str, stage: str, kit_digest: str) -> dict[str, str]:
        """Return the item key for one use case, stage and kit digest."""
        return {"pk": f"{use_case_ref}#{stage}", "sk": kit_digest}

    def get(self, use_case_ref: str, stage: str, kit_digest: str) -> StageApproval | None:
        """Read a stage approval with a consistent read; None when absent."""
        item = self._table.get_item(Key=self.key(use_case_ref, stage, kit_digest), ConsistentRead=True).get("Item")
        return None if item is None else StageApproval.model_validate_json(item["approval"])

    def _put(self, approval: StageApproval, **condition: Any) -> bool:
        from botocore.exceptions import ClientError

        item = {**self.key(approval.use_case_ref, approval.stage, approval.kit_digest),
                "approval": approval.model_dump_json(), "approval_seq": approval.approval_seq}
        try:
            self._table.put_item(Item=item, **condition)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def put_new(self, approval: StageApproval) -> bool:
        """Write a stage approval only if none exists; False when one does."""
        return self._put(approval, ConditionExpression="attribute_not_exists(pk)")

    def replace(self, approval: StageApproval, *, expected_seq: int) -> bool:
        """Replace a stage approval only if its sequence is still expected_seq."""
        return self._put(approval, ConditionExpression="approval_seq = :expected",
                         ExpressionAttributeValues={":expected": expected_seq})

    def put_model_route(self, approval: Mapping[str, Any]) -> None:
        """T10.12: the Console's approval of one model-route step, create-only; the task step reads it back."""
        self._table.put_item(Item={"pk": f"model-route#{approval['use_case_id']}", "sk": approval["ref"],
                                   "approval": json.dumps(approval, sort_keys=True)},
                             ConditionExpression="attribute_not_exists(pk)")

    def model_route(self, use_case_id: str, ref: str) -> dict | None:
        """Read the model-route approval for a use case and reference; None when absent."""
        item = self._table.get_item(Key={"pk": f"model-route#{use_case_id}", "sk": ref}, ConsistentRead=True).get("Item")
        return None if item is None else json.loads(item["approval"])


def _require_two_people(*, approved_by: str, prepared_by: str) -> str | None:
    """The current caller may not approve the attempt they prepared (ValueError, as the validator raises), unless
    hardening.toml turns separation of duties off; then the label the approval records."""
    return separation_of_duties_waiver(approved_by == prepared_by, ValueError("the approver may not be the preparer"))


def record_approval(table: ApprovalTable, *, use_case_ref: str, stage: str, kit_digest: str, approved_by: str,
                    prepared_by: str, clock: Clock, window_hours: int,
                    promoted_from: StageEvidence | None = None) -> StageApproval:
    """Record the stage approval; a retry inside the window returns the same approval (same digest).

    An approval is keyed by digest, not attempt, so a new ``attempt_seq`` of an approved digest (a retry
    after a failed run) reuses it. That reuse is safe only because the two-person rule is checked here,
    for the caller and this attempt's preparer, before any stored approval is returned: the attempt that
    starts always has a preparer and a different approver.
    """
    waiver = _require_two_people(approved_by=approved_by, prepared_by=prepared_by)
    existing = table.get(use_case_ref, stage, kit_digest)
    now = clock.now()
    if existing is not None and existing.promoted_from != promoted_from:
        # D2: the stage before re-ran, so the old approval no longer covers this promotion; a fresh one replaces it.
        fresh = StageApproval(use_case_ref=use_case_ref, stage=stage, kit_digest=kit_digest, approved_by=approved_by,
                              prepared_by=prepared_by, approved_at=now, not_after=now + timedelta(hours=window_hours),
                              approval_seq=existing.approval_seq + 1, promoted_from=promoted_from,
                              separation_of_duties=waiver)
        if not table.replace(fresh, expected_seq=existing.approval_seq):
            raise ApprovalMissing("the approval changed during the promotion; reload")
        return fresh
    if existing is not None:
        if now < existing.not_after:
            return existing
        raise ApprovalExpired("the stage window expired; request a re-approval of the same digest")
    approval = StageApproval(use_case_ref=use_case_ref, stage=stage, kit_digest=kit_digest, approved_by=approved_by,
                             prepared_by=prepared_by, approved_at=now, not_after=now + timedelta(hours=window_hours),
                             promoted_from=promoted_from, separation_of_duties=waiver)
    if table.put_new(approval):
        return approval
    winner = table.get(use_case_ref, stage, kit_digest)
    if winner is None:
        raise ApprovalMissing("the approval write lost a race and the winner is unreadable; retry")
    if winner.promoted_from != promoted_from:
        raise ApprovalMissing("a concurrent approval bound another run of the stage before; reload")
    return winner


def reapprove(table: ApprovalTable, *, use_case_ref: str, stage: str, kit_digest: str, approved_by: str,
              prepared_by: str, clock: Clock, window_hours: int) -> tuple[StageApproval, str | None]:
    """After expiry, write a fresh approval for the same digest; return it and the parked task token.

    ``prepared_by`` is the preparer of the attempt being resumed or started; the caller may not be it.
    The token stays stored until the caller's SendTaskSuccess succeeds (``clear_task_token``), so a failed
    resume is retried by calling this again inside the fresh window.
    """
    waiver = _require_two_people(approved_by=approved_by, prepared_by=prepared_by)
    existing = table.get(use_case_ref, stage, kit_digest)
    if existing is None:
        raise ApprovalMissing("no approval exists for this digest; re-approval binds the same digest only")
    if clock.now() < existing.not_after:
        return existing, existing.task_token  # a token here is a resume that has not succeeded yet
    now = clock.now()
    fresh = StageApproval.model_validate({
        **existing.model_dump(), "approved_by": approved_by, "approved_at": now,
        "not_after": now + timedelta(hours=window_hours), "approval_seq": existing.approval_seq + 1,
        "separation_of_duties": waiver})
    if not table.replace(fresh, expected_seq=existing.approval_seq):
        raise ApprovalMissing("the approval changed during re-approval; reload")
    return fresh, existing.task_token


def clear_task_token(table: ApprovalTable, approval: StageApproval) -> bool:
    """After a successful resume, drop the token with a CAS; False means a newer write (a new park) won."""
    cleared = approval.model_copy(update={"task_token": None, "approval_seq": approval.approval_seq + 1})
    return table.replace(StageApproval.model_validate(cleared.model_dump()), expected_seq=approval.approval_seq)


def require_approval(table: ApprovalTable, *, use_case_ref: str, stage: str, kit_digest: str,
                     clock: Clock) -> StageApproval:
    """Run before every mutating state: the stored approval must exist and be inside its window."""
    approval = table.get(use_case_ref, stage, kit_digest)
    if approval is None:
        raise ApprovalMissing(f"no approval of {kit_digest} for {stage}")
    if clock.now() >= approval.not_after:
        raise ApprovalExpired(f"the {stage} window ended at {approval.not_after.isoformat()}")
    return approval


def park_for_reapproval(table: ApprovalTable, *, use_case_ref: str, stage: str, kit_digest: str,
                        task_token: str) -> None:
    """Store the ``.waitForTaskToken`` token on the expired approval so re-approval can resume the run."""
    approval = table.get(use_case_ref, stage, kit_digest)
    if approval is None:
        raise ApprovalMissing("nothing to re-approve")
    parked = approval.model_copy(update={"task_token": task_token, "approval_seq": approval.approval_seq + 1})
    if not table.replace(StageApproval.model_validate(parked.model_dump()), expected_seq=approval.approval_seq):
        raise ApprovalMissing("the approval changed while parking; the flow retries")


# --- execution naming and the resolved CD steps -------------------------------------------------


def execution_name(use_case_ref: str, stage: str, attempt_seq: int) -> str:
    """``{use case}-{stage}-{attempt_seq}``, at most 80 characters; a long use case gets a digest suffix."""
    clean = re.sub(r"[^A-Za-z0-9_-]", "-", use_case_ref)
    tail = f"-{stage}-{attempt_seq}"
    if len(clean) + len(tail) > EXECUTION_NAME_MAX:
        suffix = "-" + hashlib.sha256(use_case_ref.encode()).hexdigest()[:12]
        clean = clean[: EXECUTION_NAME_MAX - len(tail) - len(suffix)] + suffix
    return clean + tail


def resolved_cd_steps(hub: CiCdBaseline, spoke_steps: tuple[str, ...] = ()) -> tuple[str, ...]:
    """The hub's flow steps plus the spoke's additions; a spoke never removes or reorders a hub step."""
    steps = spoke_steps or hub.flow_steps
    remaining = iter(steps)
    if not all(step in remaining for step in hub.flow_steps):
        raise ValueError("a spoke may add steps but never remove or reorder a hub step")
    unknown = sorted(set(steps) - set(FLOW_STEPS))
    if unknown:
        raise ValueError(f"the hook-up flow does not implement {', '.join(unknown)}; it fails closed")
    return steps


# --- preflight -----------------------------------------------------------------------------------


class KitDeclarations(ImmutableSchema):
    """What the kit declares it writes to and signs in with; each must be in the bundle's rules (F9)."""

    log_group_arns: tuple[str, ...] = ()
    cloudtrail_trail_arns: tuple[str, ...] = ()
    idp_refs: tuple[str, ...] = ()
    on_behalf_of: bool = False


# The preflight rule results for one kit digest and stage.
class PreflightReport(ImmutableSchema):
    kit_digest: str = Field(pattern=_DIGEST)
    stage: str = Field(min_length=1, max_length=64)
    results: tuple[RuleResult, ...] = Field(min_length=1)

    @property
    def passed(self) -> bool:
        """True when every blocking rule is met."""
        return all(item.status is RuleStatus.MET for item in self.results if item.blocking)

    @property
    def digest(self) -> str:
        """Return the report's content digest."""
        return content_digest(self)


def _rule(rule_id: str, status: RuleStatus, reason: str = "", source: Literal["hub", "spoke", "iam"] = "hub",
          blocking: bool = True) -> RuleResult:
    return RuleResult(rule_id=rule_id, source=source, status=status, reason=reason, blocking=blocking)


# Where each encryptable resource type names its key.
KEY_PROPERTY_PATHS: Mapping[str, tuple[str | int, ...]] = {
    "AWS::S3::Bucket": ("BucketEncryption", "ServerSideEncryptionConfiguration", 0,
                        "ServerSideEncryptionByDefault", "KMSMasterKeyID"),
    "AWS::DynamoDB::Table": ("SSESpecification", "KMSMasterKeyId"),
    "AWS::Logs::LogGroup": ("KmsKeyId",),
    "AWS::SQS::Queue": ("KmsMasterKeyId",),
    "AWS::SNS::Topic": ("KmsMasterKeyId",),
    "AWS::SecretsManager::Secret": ("KmsKeyId",),
    "AWS::BedrockAgentCore::Memory": ("EncryptionKeyArn",),
}


def _at(value: Any, path: tuple[str | int, ...]) -> Any:
    for part in path:
        if isinstance(part, int):
            value = value[part] if isinstance(value, list) and len(value) > part else None
        else:
            value = value.get(part) if isinstance(value, dict) else None
    return value


# The one key pattern a kit may create itself (v14, v24, v32): one Build-owned key per use case in both key modes;
# key_mode sets rotation only (off in per_use_case, required on in per_purpose).
BUILD_USE_CASE_KEY_PATTERN = "key-policy:build-use-case-v1"
# Encrypted resources that must all use that one key; it adds the ones whose key the gate otherwise skips.
OWN_KEY_PROPERTY_PATHS: Mapping[str, tuple[str | int, ...]] = {
    **KEY_PROPERTY_PATHS,
    "AWS::S3Vectors::VectorBucket": ("EncryptionConfiguration", "KmsKeyArn"),
    "AWS::Bedrock::Guardrail": ("KmsKeyArn",),
}
_ACCOUNT_ROOT = {"AWS": {"Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:root"}}
# The key actions the use case's encrypted resource types need (kms-access-matrix use-case-key row StageServiceRole,
# derived from kms-access-matrix/references/resource-type-key-actions.yaml), less grant management; tests/unit/test_deploy_coverage.py keeps them equal.
_SERVICE_KEY_ACTIONS = frozenset({"kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey",
                                  "kms:GenerateDataKeyWithoutPlaintext", "kms:ReEncryptFrom", "kms:ReEncryptTo"})


def _key_target(value: Any) -> str | None:
    """The logical ID ``value`` names with ``Fn::GetAtt <id>.Arn``, else ``None``."""
    if not isinstance(value, dict) or set(value) != {"Fn::GetAtt"}:
        return None
    target = value["Fn::GetAtt"]
    parts = target.split(".", 1) if isinstance(target, str) else list(target)
    return parts[0] if len(parts) == 2 and parts[1] == "Arn" and isinstance(parts[0], str) else None


def own_key_policy_findings(policy: Any) -> list[str]:
    """The Build use-case key pattern: account-root administration, services only use the key from this account."""
    findings = []
    statements = _statements(policy)
    if not statements:
        findings.append("the key has no readable key policy")
    for index, statement in enumerate(statements):
        name = statement.get("Sid") or f"statement {index}"
        if statement.get("Effect") != "Allow" or {"NotPrincipal", "NotAction", "NotResource"} & set(statement):
            findings.append(f"{name} is not a plain Allow")
            continue
        principal = statement.get("Principal")
        if principal == _ACCOUNT_ROOT:
            continue
        action = statement.get("Action")
        actions = [action] if isinstance(action, str) else action if isinstance(action, list) else [None]
        account = ((statement.get("Condition") or {}).get("StringEquals") or {}).get("aws:SourceAccount")
        if (isinstance(principal, dict) and set(principal) == {"Service"} and isinstance(principal["Service"], str)
                and account == {"Ref": "AWS::AccountId"} and all(item in _SERVICE_KEY_ACTIONS for item in actions)):
            continue
        findings.append(f"{name} grants outside the pattern (account root, or a service in this account using the key)")
    return findings


def _resolved_flag(value: Any, template: Mapping[str, Any], parameters: Mapping[str, str]) -> bool | None:
    """A boolean property, through ``Fn::If`` on a ``Fn::Equals [Ref, literal]`` condition; ``None`` when unreadable."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    branches = value.get("Fn::If") if isinstance(value, dict) and set(value) == {"Fn::If"} else None
    if not (isinstance(branches, list) and len(branches) == 3 and isinstance(branches[0], str)):
        return None
    equals = ((template.get("Conditions") or {}).get(branches[0]) or {})
    pair = equals.get("Fn::Equals") if isinstance(equals, dict) else None
    if not (isinstance(pair, list) and len(pair) == 2):
        return None
    left, right = (parameters.get(item["Ref"]) if isinstance(item, dict) and set(item) == {"Ref"} else item
                   for item in pair)
    if not (isinstance(left, str) and isinstance(right, str)):
        return None
    return _resolved_flag(branches[1] if left == right else branches[2], template, parameters)


KEY_MODES = frozenset({"per_use_case", "per_purpose"})


def _own_key_findings(template: Mapping[str, Any], rules: KeysStorageRules, key_mode: str | None,
                      resources: Mapping[str, Any], parameters: Mapping[str, str]) -> tuple[str | None, list[str]]:
    """The kit's own key and why it is not acceptable (empty when it is)."""
    keys = sorted(name for name, body in resources.items() if body.get("Type") == "AWS::KMS::Key")
    reasons = []
    if key_mode not in KEY_MODES:
        reasons.append(f"a kit creates its own key only in key_mode per_use_case or per_purpose, not {key_mode}")
    if rules.key_policy_pattern_ref != BUILD_USE_CASE_KEY_PATTERN:
        reasons.append(f"the bundle's key rules do not name {BUILD_USE_CASE_KEY_PATTERN}")
    if len(keys) != 1:
        return None, [*reasons, f"the kit creates {len(keys)} keys, not one"]
    (own,) = keys
    properties = resources[own].get("Properties") or {}
    reasons += own_key_policy_findings(properties.get("KeyPolicy"))
    if key_mode == "per_purpose" and _resolved_flag(properties.get("EnableKeyRotation"), template, parameters) is not True:
        reasons.append(f"{own} does not turn automatic rotation on, which key_mode per_purpose requires (v32)")
    for name, body in sorted(resources.items()):
        path = OWN_KEY_PROPERTY_PATHS.get(body.get("Type"))
        if path is not None and _key_target(_at(body.get("Properties") or {}, path)) != own:
            reasons.append(f"{name} does not use the kit's one key {own}")
    return own, reasons


# A use-case key ARN -> "" when it is this use case's key, else why not (decision 14: no hub publish per use case).
UseCaseKeyCheck = Callable[[str], str]


def key_results(template: Mapping[str, Any], rules: KeysStorageRules,
                parameters: Mapping[str, str], key_mode: str | None = None,
                use_case_key: UseCaseKeyCheck | None = None) -> list[RuleResult]:
    """The gate's key check (v24, F4): every encryptable resource uses an approved customer-managed key.

    Approved is a bundle key ARN (the hub's platform key), the use case's own key by its tags (``use_case_key``),
    or the kit's own key when the Build use-case key pattern holds."""
    results = []
    resources = template.get("Resources") or {}
    required = set(rules.encryption_required_resource_types)
    own = None
    for name, body in sorted(resources.items()):
        kind = body.get("Type")
        if kind not in KEY_PROPERTY_PATHS and kind not in required:
            continue
        rule_id = f"hub:key:{name}"
        if kind not in KEY_PROPERTY_PATHS:
            results.append(_rule(rule_id, RuleStatus.UNKNOWN, f"{kind} must be encrypted; AIGP cannot read its key"))
            continue
        value = _at(body.get("Properties") or {}, KEY_PROPERTY_PATHS[kind])
        if isinstance(value, dict) and set(value) == {"Ref"}:
            value = parameters.get(value["Ref"], value)
        if value is None:
            results.append(_rule(rule_id, RuleStatus.MISSING, f"{name} ({kind}) is not encrypted with a KMS key"))
        elif not isinstance(value, str):
            target = _key_target(value)
            if target is not None and (resources.get(target) or {}).get("Type") == "AWS::KMS::Key":
                own = own or _own_key_findings(template, rules, key_mode, resources, parameters)
                if own[0] == target and not own[1]:
                    results.append(_rule(rule_id, RuleStatus.MET))
                    continue
                reason = f"{name} uses the key the kit creates, outside the Build use-case key pattern: "
                results.append(_rule(rule_id, RuleStatus.MISSING, (reason + "; ".join(own[1]))[:1000]))
                continue
            results.append(_rule(rule_id, RuleStatus.MISSING if "Fn::GetAtt" in value else RuleStatus.UNKNOWN,
                                 f"{name} uses a key the kit creates or computes; only bundle keys are approved"))
        elif value not in rules.kms_key_arns:
            why = use_case_key(value) if use_case_key else "no use-case key check"
            if not why:
                results.append(_rule(rule_id, RuleStatus.MET))
                continue
            results.append(_rule(rule_id, RuleStatus.MISSING, f"{name} uses {value[:200]}, which is not an "
                                 f"approved key ARN in the bundle's key rules nor the use case's key ({why})"[:1000]))
        else:
            results.append(_rule(rule_id, RuleStatus.MET))
    return results


def _statements(document: Any) -> list[dict]:
    statements = document.get("Statement", []) if isinstance(document, dict) else []
    return [statements] if isinstance(statements, dict) else [item for item in statements if isinstance(item, dict)]


def _denied(action: str, denied: tuple[str, ...]) -> bool:
    pattern = re.compile("^" + re.escape(action.lower()).replace(r"\*", ".*").replace(r"\?", ".") + "$")
    return any(pattern.match(item.lower()) for item in denied)


def boundary_results(template: Mapping[str, Any], *, boundary_arn: str,
                     denied_actions: tuple[str, ...], parameters: Mapping[str, str] | None = None) -> list[RuleResult]:
    """Every kit role carries the Control boundary and allows no hub-denied action; blocks in both profiles."""
    results = []
    for name, body in sorted((template.get("Resources") or {}).items()):
        if body.get("Type") != "AWS::IAM::Role":
            continue
        properties = body.get("Properties") or {}
        boundary = _resolved(properties.get("PermissionsBoundary"), parameters or {})
        results.append(_rule(f"iam:boundary:{name}", RuleStatus.MET if boundary == boundary_arn else RuleStatus.MISSING,
                             "" if boundary == boundary_arn else f"{name} does not carry the Control permissions boundary",
                             source="iam"))
        actions = [action for policy in properties.get("Policies") or [] for statement in
                   _statements(policy.get("PolicyDocument")) if statement.get("Effect") == "Allow"
                   for action in ([statement.get("Action")] if isinstance(statement.get("Action"), str)
                                  else statement.get("Action") or [])]
        hits = sorted({action for action in actions if not isinstance(action, str) or _denied(action, denied_actions)},
                      key=str)
        results.append(_rule(f"iam:denied_actions:{name}", RuleStatus.MISSING if hits else RuleStatus.MET,
                             f"{name} allows hub-denied actions: {', '.join(map(str, hits))[:900]}" if hits else "",
                             source="iam"))
    return results


# --- memory rules (CTL-8, gap 33) ----------------------------------------------------------------

_CFN_STRATEGY_TYPES = {
    "SemanticMemoryStrategy": MemoryStrategyType.SEMANTIC,
    "SummaryMemoryStrategy": MemoryStrategyType.SUMMARIZATION,
    "UserPreferenceMemoryStrategy": MemoryStrategyType.USER_PREFERENCE,
    "EpisodicMemoryStrategy": MemoryStrategyType.EPISODIC,
    "CustomMemoryStrategy": MemoryStrategyType.CUSTOM,
}
# The data-plane actions that read or write memory content; a wildcard that covers one counts.
MEMORY_DATA_ACTIONS = tuple(f"bedrock-agentcore:{name}" for name in (
    "CreateEvent", "GetEvent", "ListEvents", "DeleteEvent", "ListSessions", "ListActors",
    "RetrieveMemoryRecords", "ListMemoryRecords", "GetMemoryRecord", "DeleteMemoryRecord",
    "BatchCreateMemoryRecords", "BatchUpdateMemoryRecords", "BatchDeleteMemoryRecords"))
_UNREADABLE = object()  # an intrinsic or a value the read-back does not show: the check is UNKNOWN


def _resolved(value: Any, parameters: Mapping[str, str]) -> Any:
    if isinstance(value, dict) and set(value) == {"Ref"}:
        value = parameters.get(value["Ref"], value)
    return value


def _days(value: Any) -> Any:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else _UNREADABLE


def _memory_result(rule_id: str, rules: MemoryRules, *, event_days: Any, key_arn: Any,
                   strategies: list[tuple[Any, MemoryStrategyType | None, Any]] | None,
                   namespace_keys: Mapping[str, tuple] | None) -> RuleResult:
    """One memory resource against the hub rules: expiries are upper bounds, Controller strategies stay."""
    missing, unknown = [], []
    if event_days is _UNREADABLE or event_days is None:
        unknown.append("event expiry is not a value AIGP can read")
    elif event_days > rules.event_expiry_days:
        missing.append(f"events expire after {event_days} days, over the hub's {rules.event_expiry_days}")
    if rules.encryption_key_arn is not None and key_arn != rules.encryption_key_arn:
        (missing if key_arn is None or isinstance(key_arn, str) else unknown).append(
            "memory is not encrypted with the hub's memory key")
    if strategies is None:
        unknown.append("the strategies are not a list AIGP can read")
        strategies = []
    if len(strategies) > rules.max_strategies:
        missing.append(f"{len(strategies)} strategies, over the hub's limit of {rules.max_strategies}")
    found = {name: kind for name, kind, _ in strategies}
    controller = {rule.name: rule for rule in rules.strategies}
    missing += [f"removes or changes the {rule.type.value} strategy {rule.name}"
                for rule in rules.strategies if found.get(rule.name) is not rule.type]
    for name, _, days in strategies:
        rule = controller.get(name)
        limits = [x for x in (rules.record_expiry_days, rule and rule.record_expiry_days) if x is not None]
        if not limits:
            continue
        if days is _UNREADABLE:
            unknown.append(f"strategy {name}: record expiry is not a value AIGP can read")
        elif days is None or days > min(limits):
            missing.append(f"strategy {name} keeps records longer than {min(limits)} days")
    if rules.namespace_keys and namespace_keys is None:
        unknown.append("the namespace keys are not a list AIGP can read")
    elif rules.namespace_keys:
        missing += [f"namespace key {key.key} is missing or differs from the hub's" for key in rules.namespace_keys
                    if namespace_keys.get(key.key) != (tuple(sorted(key.allowed_values)), key.regex_pattern)]
    if missing:
        return _rule(rule_id, RuleStatus.MISSING, "; ".join(missing + unknown)[:1000])
    if unknown:
        return _rule(rule_id, RuleStatus.UNKNOWN, "; ".join(unknown)[:1000])
    return _rule(rule_id, RuleStatus.MET)


def _namespace_keys(entries: Any, key: str, validation: str, allowed: str, regex: str) -> dict | None:
    if not isinstance(entries, list):
        return None if entries is not None else {}
    return {item.get(key): (tuple(sorted((item.get(validation) or {}).get(allowed) or ())),
                            (item.get(validation) or {}).get(regex))
            for item in entries if isinstance(item, dict)}


def memory_results(template: Mapping[str, Any], rules: MemoryRules,
                   parameters: Mapping[str, str]) -> list[RuleResult]:
    """The gate's memory check on the kit: every memory resource and memory-access statement meets the hub."""
    results = []
    resources = sorted((template.get("Resources") or {}).items())
    for name, body in resources:
        if body.get("Type") != "AWS::BedrockAgentCore::Memory":
            continue
        properties = body.get("Properties") or {}
        raw = properties.get("MemoryStrategies") or []
        strategies = None
        if isinstance(raw, list) and all(isinstance(item, dict) and len(item) == 1 for item in raw):
            strategies = []
            for item in raw:
                (kind, spec), = item.items()
                spec = spec if isinstance(spec, dict) else {}
                days = (spec.get("RecordExpirySpecification") or {}).get(
                    "RecordExpiryDurationDays", spec.get("RecordExpiryDurationDays"))
                strategies.append((spec.get("Name"), _CFN_STRATEGY_TYPES.get(kind),
                                   _days(_resolved(days, parameters))))
        results.append(_memory_result(
            f"hub:memory:{name}", rules,
            event_days=_days(_resolved(properties.get("EventExpiryDuration"), parameters)),
            key_arn=_resolved(properties.get("EncryptionKeyArn"), parameters),
            strategies=strategies,
            namespace_keys=_namespace_keys(properties.get("NamespaceKeys"), "Key", "Validation",
                                           "AllowedValues", "RegexPattern")))
    if not rules.iam_condition_keys:
        return results
    required = {key.lower() for key in rules.iam_condition_keys}
    for name, body in resources:
        properties = body.get("Properties") or {}
        if body.get("Type") == "AWS::IAM::Role":
            documents = [policy.get("PolicyDocument") for policy in properties.get("Policies") or []]
        elif body.get("Type") in {"AWS::IAM::Policy", "AWS::IAM::ManagedPolicy"}:
            documents = [properties.get("PolicyDocument")]
        else:
            continue
        gaps = []
        for statement in (item for document in documents for item in _statements(document)):
            if statement.get("Effect") != "Allow":
                continue
            actions = statement.get("Action")
            actions = [actions] if isinstance(actions, str) else actions or []
            grants = "NotAction" in statement or any(
                not isinstance(action, str) or _denied(action, MEMORY_DATA_ACTIONS) for action in actions)
            conditions = statement.get("Condition")
            present = {key.lower() for block in (conditions.values() if isinstance(conditions, dict) else ())
                       if isinstance(block, dict) for key in block}
            if grants and required - present:
                gaps.append(statement.get("Sid") or "unnamed statement")
        if gaps:
            results.append(_rule(f"hub:memory:iam:{name}", RuleStatus.MISSING,
                                 f"memory access without the hub conditions {sorted(rules.iam_condition_keys)}: "
                                 f"{', '.join(map(str, gaps))}"[:1000]))
    return results


def memory_readback_result(response: Mapping[str, Any] | None, rules: MemoryRules) -> RuleResult:
    """Read-back of one deployed memory (``GetMemory``) against the hub rules; absent memory is MISSING."""
    memory = (response or {}).get("memory")
    if not isinstance(memory, dict):
        return _rule("hub:memory:readback", RuleStatus.MISSING, "the memory resource was not found")
    strategies = []
    for item in memory.get("strategies") or []:
        # shortcut: this botocore model shows no record expiry; read it under the CloudFormation name in
        # lower camel case, and treat its absence as UNKNOWN until the model carries it.
        spec = item.get("recordExpirySpecification") or {}
        days = spec.get("recordExpiryDurationDays", item.get("recordExpiryDurationDays", _UNREADABLE))
        kind = item.get("type")
        strategies.append((item.get("name"),
                           MemoryStrategyType(kind) if kind in set(MemoryStrategyType) else None, _days(days)))
    return _memory_result("hub:memory:readback", rules, event_days=_days(memory.get("eventExpiryDuration")),
                          key_arn=memory.get("encryptionKeyArn"), strategies=strategies,
                          namespace_keys=_namespace_keys(memory.get("namespaceKeys"), "key", "validation",
                                                         "allowedValues", "regexPattern"))


def declaration_results(declared: KitDeclarations, bundle: ControlBundle) -> list[RuleResult]:
    """The kit declares only the bundle's approved sinks and identity rules (F9)."""
    checks = [
        ("hub:sinks:log_groups", set(declared.log_group_arns) - set(bundle.sinks.log_group_arns)),
        ("hub:sinks:trails", set(declared.cloudtrail_trail_arns) - set(bundle.sinks.cloudtrail_trail_arns)),
        ("hub:identity:idps", set(declared.idp_refs) - set(bundle.identity.approved_idp_refs)),
        ("hub:identity:on_behalf_of",
         {"on_behalf_of"} if declared.on_behalf_of and not bundle.identity.on_behalf_of_allowed else set()),
    ]
    return [_rule(rule_id, RuleStatus.MISSING if extra else RuleStatus.MET,
                  f"not approved by the bundle: {', '.join(sorted(extra))[:900]}" if extra else "")
            for rule_id, extra in checks]


def pin_results(kit: HookupKit, bundle: ControlBundle, *, stage: str, cd_stages: tuple[str, ...]) -> list[RuleResult]:
    """Gap 39 and L1: the kit pins the approved bundle, and the stage is in the kit and the resolved CD."""
    pinned = kit.control_bundle_digest == bundle.digest and kit.approved_bundle_version == bundle.version
    staged = stage in kit.stages and stage in cd_stages
    covered = covers_cd_stages(kit.stages, cd_stages)  # EXE-4: a release never skips a resolved CD stage
    return [
        _rule("hub:cd_stages", RuleStatus.MET if covered else RuleStatus.MISSING,
              "" if covered else f"the kit stages {', '.join(kit.stages)} skip or reorder a resolved CD stage "
                                 f"({', '.join(cd_stages)})"),
        _rule("hub:bundle_pin", RuleStatus.MET if pinned else RuleStatus.MISSING,
              "" if pinned else "the kit pins another bundle digest or version than the loaded hub bundle"),
        _rule("hub:stage", RuleStatus.MET if staged else RuleStatus.MISSING,
              "" if staged else f"{stage} is not a stage of both the kit and the resolved CD"),
    ]


REGISTRY_RULE = "hub:registry_approved"
# GetRegistryRecord(registry id, record id) on the stage's Agent Registry (AgentRegistryControlPlane.get_record).
RegistryGet = Callable[[str, str], Mapping[str, Any]]


def registry_deployed(kit: HookupKit, template: Mapping[str, Any]) -> dict[str, str]:
    """What the gate requires an APPROVED record for: every registry artifact of the signed template
    (``hookup_kit.registry_artifacts``, the same set Build wrote records for), each at the kit digest."""
    return dict.fromkeys(registry_artifacts(kit.use_case_ref, template), kit.digest)


# The gate's refusal codes (``aigp explain <code>`` reads this table): code -> cause.
REGISTRY_REFUSALS = {
    "registry_record_missing": "no registry record for the artifact: the hook-up input registry_record_ids names none, "
                               "or the kit has no registry artifact",
    "registry_unreachable": "registry unreachable: no stage registry, or GetRegistryRecord failed (fail closed)",
    "registry_record_not_approved": "record not approved: its status is not APPROVED",
    "registry_record_differs": "record differs from the approved name or version the request names",
    "registry_artifact_differs": "artifact differs from approved: customMetadata.artifact_digest is another digest",
    "registry_artifact_unknown": "registry_record_ids names an artifact this kit does not deploy",
}


def _registry_refusal(artifact: str, digest: str, entry: Any, registry_id: str | None,
                      get_record: RegistryGet | None) -> str:
    """Why one artifact may not reach Execution, ending in its code ("" when its record is APPROVED and matches)."""
    if entry is None:
        return f"no registry record for {artifact} [registry_record_missing]"
    try:
        ref = RegistryRecordRef.model_validate(entry)
    except ValueError:
        return f"no registry record for {artifact} (malformed entry) [registry_record_missing]"
    if not registry_id or get_record is None:
        return f"registry unreachable for {artifact}: no Agent Registry for this stage [registry_unreachable]"
    try:
        record = get_record(registry_id, ref.record_id)
    except Exception as error:  # fail closed: any lookup failure refuses, never reads as approved
        return f"registry unreachable for {artifact}: {error_code(error)} [registry_unreachable]"
    if record.get("status") != "APPROVED":
        return f"record not approved for {artifact} ({record.get('status') or 'no status'}) [registry_record_not_approved]"
    if (record.get("name"), record.get("recordVersion")) != (ref.name, ref.record_version):
        return f"record differs from the approved name or version for {artifact} [registry_record_differs]"
    if (record.get("customMetadata") or {}).get("artifact_digest") != digest:
        return f"artifact differs from approved for {artifact} [registry_artifact_differs]"
    return ""


def registry_result(deployed: Mapping[str, str], records: Mapping[str, Any] | None, *, registry_id: str | None,
                    get_record: RegistryGet | None) -> RuleResult:
    """Only an APPROVED Agent Registry record of this stage's registry, of exactly this package digest, deploys.

    ``deployed``: artifact ref -> the digest being deployed (``registry_deployed``: every artifact at the kit digest).
    ``records`` is the hook-up input ``registry_record_ids``: artifact ref -> ``RegistryRecordRef``.
    A missing map or entry, an entry for another artifact, no artifact at all, or any registry error refuses.
    """
    records = records if isinstance(records, Mapping) else {}
    if not deployed:
        return _rule(REGISTRY_RULE, RuleStatus.MISSING, "the kit has no registry artifact [registry_record_missing]")
    reasons = [_registry_refusal(artifact, digest, records.get(artifact), registry_id, get_record)
               for artifact, digest in deployed.items()]
    reasons += [f"{artifact} is not an Execution artifact of this kit [registry_artifact_unknown]"
                for artifact in sorted(set(records) - set(deployed))]
    reasons = [item for item in reasons if item]
    return _rule(REGISTRY_RULE, RuleStatus.MISSING if reasons else RuleStatus.MET, "; ".join(reasons)[:1000])


def preflight(*, kit: HookupKit, stage: str, template: Mapping[str, Any], parameters: Mapping[str, str],
              bundle: ControlBundle, hub: ControlCatalog, declarations: KitDeclarations,
              iam_report: IamAnalysisReport | None, iam_analysis: str, boundary_arn: str,
              spoke_cd_steps: tuple[str, ...] = (), key_mode: str | None = None,
              use_case_key: UseCaseKeyCheck | None = None) -> PreflightReport:
    """Read-only: every check is named with why it failed (G17). Nothing here writes."""
    results: list[RuleResult] = []
    # CloudFormation applies a declared Default to every parameter the stage file leaves out; the checks read the same.
    parameters = {**{name: str(spec["Default"]) for name, spec in (template.get("Parameters") or {}).items()
                     if isinstance(spec, dict) and "Default" in spec}, **parameters}
    if hub.ci_cd is None:
        results.append(_rule("hub:ci_cd", RuleStatus.UNKNOWN, "the hub catalog has no CI and CD baseline"))
        cd_stages: tuple[str, ...] = ()
    else:
        cd_stages = hub.ci_cd.cd_stages
        try:
            resolved_cd_steps(hub.ci_cd, spoke_cd_steps)
            results.append(_rule("hub:ci_cd", RuleStatus.MET))
        except ValueError as error:
            results.append(_rule("hub:ci_cd", RuleStatus.MISSING, str(error)))
    if iam_report is not None and (iam_report.subject_kind != "plan" or iam_report.subject_digest != kit.digest):
        iam_report = None  # an analysis of anything but this kit's plan counts as absent
    results += [*pin_results(kit, bundle, stage=stage, cd_stages=cd_stages),
                *key_results(template, bundle.keys_storage, parameters, key_mode, use_case_key),
                *memory_results(template, bundle.memory_rules, parameters),
                *declaration_results(declarations, bundle),
                *boundary_results(template, boundary_arn=boundary_arn, denied_actions=bundle.denied_iam_actions,
                                  parameters=parameters),
                *iam_results(iam_report, iam_analysis)]
    return PreflightReport(kit_digest=kit.digest, stage=stage, results=tuple(results))


# F1.2: the one create-time-only list X-1 owns; the same rules tools/check_cfn.py --change-set applies.
# The Lambda zip has no infra/ folder, so build_bundle.py ships the same file next to this module.
_BUNDLED_CREATE_TIME_ONLY = Path(__file__).resolve().with_name("create-time-only.yaml")
CREATE_TIME_ONLY_FILE = (_BUNDLED_CREATE_TIME_ONLY if _BUNDLED_CREATE_TIME_ONLY.is_file()
                         else Path(__file__).resolve().parents[4] / "infra/create-time-only.yaml")


# The one kit guard file: AIGP owns it, kits keep no copy. probe_kit.py checks every kit with it and the kit records its
# digest (kit-manifest.json guard_rules, signed); build_bundle.py ships it here for the Lambda, as the list above.
_BUNDLED_KIT_GUARD = Path(__file__).resolve().with_name("use-case-dedicated-services.guard")
KIT_GUARD_FILE = (_BUNDLED_KIT_GUARD if _BUNDLED_KIT_GUARD.is_file()
                  else Path(__file__).resolve().parents[4] / "infra/guard/use-case-dedicated-services.guard")


# The one tag policy (guard/tag-policy.json, value-owners id tag-policy); build_bundle.py ships it here for the Lambda.
_BUNDLED_TAG_POLICY = Path(__file__).resolve().with_name("tag-policy.json")
TAG_POLICY_FILE = (_BUNDLED_TAG_POLICY if _BUNDLED_TAG_POLICY.is_file()
                   else Path(__file__).resolve().parents[4] / "infra/guard/tag-policy.json")


def resource_rule(rule_id: str, path: Path = TAG_POLICY_FILE) -> dict[str, Any]:
    """One tag policy resource_rules row (arn_pattern, required_tags) by id; a missing id raises KeyError."""
    return {rule["id"]: rule for rule in json.loads(path.read_text(encoding="utf-8"))["resource_rules"]["rules"]}[rule_id]


def required_tags(environment: str | None, capability: str, *, use_case_ref: str | None = None,
                  stage: str | None = None, policy: Mapping[str, Any] | None = None) -> dict[str, str]:
    """The tag policy's required tags of one stack, with the kit's use-case and stage tags when given (the hook-up
    stage stacks; host.py and live_state.py through live_state.required_tags). No environment: every required tag but
    aigp:environment. A missing capability, or a use case without its stage, raises ValueError."""
    policy = policy or json.loads(TAG_POLICY_FILE.read_text(encoding="utf-8"))
    if not capability:
        raise ValueError("the tag policy needs a capability (aigp:capability) for every stack")
    inputs = {"environment": environment, "capability": capability}
    tags = {key: rule["value"] if "value" in rule else inputs[rule["from"]]
            for key, rule in policy["required_tags"].items()}
    tags = {key: value for key, value in tags.items() if value}
    if use_case_ref or stage:
        if not (use_case_ref and stage):
            raise ValueError("a kit resource needs both its use case and its stage (aigp:use-case-ref, aigp:stage)")
        tags.update({"aigp:use-case-ref": use_case_ref, "aigp:stage": stage})
    return tags


def stage_stack_tags(*, use_case_ref: str, stage: str, parameters: Mapping[str, str],
                     path: Path = TAG_POLICY_FILE) -> list[dict[str, str]]:
    """The CreateChangeSet Tags of a hook-up stage stack: the policy's kit capability, the environment from the kit's
    environment parameter (probe_kit.py fills it per stage), the use case and the stage of this run."""
    policy = json.loads(path.read_text(encoding="utf-8"))
    kit = policy["kit"]
    environment = parameters.get(kit["parameters"]["aigp:environment"])
    if not environment:
        raise PreflightFailed(f"the stage parameters name no {kit['parameters']['aigp:environment']} (aigp:environment)")
    tags = required_tags(environment, kit["capability"], use_case_ref=use_case_ref, stage=stage, policy=policy)
    return [{"Key": key, "Value": value} for key, value in sorted(tags.items())]


def kit_guard_rules(path: Path = KIT_GUARD_FILE) -> dict[str, str]:
    """The guard rules a kit must have passed, as the generator records them (file name -> digest)."""
    return {path.name: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}


def guard_rules_result(recorded: Any, path: Path = KIT_GUARD_FILE) -> RuleResult:
    """A kit checked with any guard rules but AIGP's (a kit repository's own copy, or none) is refused."""
    try:
        expected = kit_guard_rules(path)
    except OSError as error:
        return _rule("hub:guard_rules", RuleStatus.UNKNOWN, f"AIGP's kit guard file is unreadable: {error}")
    if recorded != expected:
        return _rule("hub:guard_rules", RuleStatus.MISSING,
                     f"the kit was checked with guard rules {recorded!r}, not AIGP's {expected}"[:1000])
    return _rule("hub:guard_rules", RuleStatus.MET)


def load_create_time_only(path: Path | None = None) -> Mapping[str, Any]:
    """Read the list; a missing or malformed file fails closed (every change set is then refused)."""
    import yaml

    path = Path(os.environ.get("AIGP_CREATE_TIME_ONLY_FILE", CREATE_TIME_ONLY_FILE)) if path is None else path
    rules = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(rules, dict) or not isinstance(rules.get("properties"), dict) \
            or not isinstance(rules.get("no_replacement_prefixes"), list):
        raise ValueError(f"{path.name} is not a create-time-only list")
    return rules


def change_set_results(changes: list[Mapping[str, Any]], rules: Mapping[str, Any] | None = None) -> list[RuleResult]:
    """Refuse a change set that edits a create-time-only property or replaces a protected resource."""
    try:
        rules = load_create_time_only() if rules is None else rules
    except (OSError, ValueError) as error:
        return [_rule("hub:create_time_only", RuleStatus.UNKNOWN, f"the create-time-only list is unreadable: {error}")]
    prefixes = tuple(rules["no_replacement_prefixes"])
    results = []
    for change in changes:
        resource = change.get("ResourceChange") or {}
        kind, name = resource.get("ResourceType", ""), resource.get("LogicalResourceId", "?")
        if resource.get("Action") != "Modify":
            continue
        frozen = set(rules["properties"].get(kind) or ())
        touched = sorted({str((detail.get("Target") or {}).get("Name") or "").split(".", 1)[0]
                          for detail in resource.get("Details") or []
                          if (detail.get("Target") or {}).get("Attribute") == "Properties"} & frozen)
        replaced = resource.get("Replacement") in {"True", "Conditional"} and kind.startswith(prefixes)
        if touched or replaced:
            reason = (f"{name} changes create-time-only {', '.join(touched)}" if touched
                      else f"{name} ({kind}) would be replaced ({resource.get('Replacement')})")
            results.append(_rule(f"hub:create_time_only:{name}", RuleStatus.MISSING, reason))
    return results or [_rule("hub:create_time_only", RuleStatus.MET)]


# --- read back: live facts and the quarantined binding --------------------------------------------


def binding_ref(use_case_ref: str, stage: str) -> str:
    """Return the Gateway binding document reference for a use case and stage."""
    return f"gateway-binding:{use_case_ref}:{stage}"


def create_quarantined_binding(documents: MutableMapping, *, use_case_ref: str, stage: str, client_ref: str) -> None:
    """D6: the binding is created quarantined; only read-back flips it to verified."""
    ref = binding_ref(use_case_ref, stage)
    put_once(documents, ref, WorkerDocument(document_ref=ref, version=1, attributes={
        "client_ref": client_ref, "state": BindingState.QUARANTINED.value}))


def binding_state(documents: Mapping, *, use_case_ref: str, stage: str) -> BindingState:
    """Return the binding's state; QUARANTINED when no binding document exists."""
    document = documents.get(binding_ref(use_case_ref, stage))
    return BindingState.QUARANTINED if document is None else BindingState(document.attributes["state"])


def _put_binding_state(documents: MutableMapping, ref: str, current: WorkerDocument, state: BindingState) -> None:
    """Move one binding document to ``state`` with a CAS on its version (D6)."""
    moved = current.model_copy(update={"attributes": {**current.attributes, "state": state.value},
                                       "version": current.version + 1})
    conditional = getattr(documents, "put_if_version", None)
    if conditional is not None:
        if not conditional(ref, moved, expected_version=current.version):
            raise PreflightFailed("the binding changed during read-back; the flow retries")
    else:
        documents[ref] = moved


def read_back(receipt: PlatformFactsReceipt, *, use_case_ref: str, expected_fact_digests: Mapping[str, str],
              documents: MutableMapping) -> PlatformFactsReceipt:
    """D7: assert each live-fact digest after apply, then flip the binding to verified with a CAS (D6).

    A read-back that finds a live fact off the plan moves an earlier VERIFIED binding back to quarantined: the
    installed stage no longer matches what was verified, so the Gateway refuses it (fail closed).
    """
    facts = {fact.name: fact.value for fact in receipt.facts}
    wrong = sorted(name for name, digest in expected_fact_digests.items()
                   if name not in facts or "sha256:" + hashlib.sha256(facts[name].encode()).hexdigest() != digest)
    ref = binding_ref(use_case_ref, receipt.stage)
    current = documents.get(ref)
    if wrong:
        if current is not None and current.attributes["state"] == BindingState.VERIFIED.value:
            _put_binding_state(documents, ref, current, BindingState.QUARANTINED)
        raise PreflightFailed(f"live facts differ from the plan after apply: {', '.join(wrong)}")
    if current is None:
        raise PreflightFailed("no quarantined binding exists to verify")
    if current.attributes["state"] != BindingState.VERIFIED.value:
        _put_binding_state(documents, ref, current, BindingState.VERIFIED)
    return receipt.model_copy(update={"binding_state": BindingState.VERIFIED})


# --- CD for spoke MCP servers (Execute spoke, v25) -------------------------------------------------


# One spoke MCP server to create as a Gateway target for the use case.
class SpokeMcpTarget(ImmutableSchema):
    server_id: str = _REF
    target_name: str = Field(pattern=r"^[A-Za-z0-9-]{1,100}$")
    endpoint: str = Field(pattern=r"^https://\S+$")
    outbound_credential_provider_arn: str = Field(pattern=r"^arn:aws[a-z-]*:bedrock-agentcore:")
    tool_names: tuple[str, ...] = Field(min_length=1)
    policy_refs: tuple[str, ...] = Field(min_length=1)


def spoke_mcp_targets(spoke: ControlCatalog, *, spoke_ref: str, use_case_ref: str, server_ids: tuple[str, ...],
                      credential_providers: Mapping[str, str], region: str,
                      record_status: Callable[[str], str]) -> tuple[SpokeMcpTarget, ...]:
    """One Gateway target per spoke server the kit uses whose Registry record is APPROVED (``record_status``: the
    record ARN's GetRegistryRecord status; its errors propagate); anything outside the catalog is refused."""
    if spoke.level is not CatalogLevel.SPOKE:
        raise ValueError("spoke MCP servers come from the spoke catalog; shared servers are wired in E1")
    servers = {item.server_id: item for item in spoke.mcp_servers}
    targets = []
    for server_id in server_ids:
        server = servers.get(server_id)
        if server is None:
            raise ValueError(f"{server_id} is not an MCP server in the spoke catalog")
        status = record_status(server.registry_record_arn)
        if status != "APPROVED":
            raise ValueError(f"record not approved for {server_id} ({status or 'no status'})")
        if server.allowed_spoke_refs and spoke_ref not in server.allowed_spoke_refs:
            raise ValueError(f"{server_id} is not allowed for {spoke_ref}")
        if server.allowed_use_case_refs and use_case_ref not in server.allowed_use_case_refs:
            raise ValueError(f"{server_id} is not allowed for {use_case_ref}")
        provider = credential_providers.get(server_id)
        if provider is None:
            raise ValueError(f"{server_id} has no outbound credential provider")
        endpoint = server.endpoint or (f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
                                       f"{quote(server.server_arn or '', safe='')}/invocations?qualifier=DEFAULT")
        name = re.sub(r"[^A-Za-z0-9-]", "-", f"{spoke_ref}-{server_id}")[:100]
        targets.append(SpokeMcpTarget(server_id=server_id, target_name=name, endpoint=endpoint,
                                      outbound_credential_provider_arn=provider,
                                      tool_names=tuple(item.tool_name for item in server.tool_policies),
                                      policy_refs=tuple(item.policy_ref for item in server.tool_policies)))
    return tuple(targets)


def create_gateway_target_request(gateway_id: str, target: SpokeMcpTarget, *, kit_digest: str) -> dict[str, Any]:
    """The ``CreateGatewayTarget`` call for one spoke server; the client token makes a retry a no-op."""
    token = hashlib.sha256(f"{kit_digest}:{target.target_name}".encode()).hexdigest()[:64]
    return {
        "gatewayIdentifier": gateway_id,
        "name": target.target_name,
        "clientToken": token,
        "targetConfiguration": {"mcp": {"mcpServer": {"endpoint": target.endpoint}}},
        "credentialProviderConfigurations": [{
            "credentialProviderType": "OAUTH",
            "credentialProvider": {"oauthCredentialProvider": {"providerArn": target.outbound_credential_provider_arn,
                                                               "scopes": []}},
        }],
    }


# --- after the stack: guarded cleanup, failure evidence, doctor (deploy-readiness track C) -------------------
#
# Attempt 5 (2026-11-11T02:58Z): a failed create rolled back while two GatewayTargets were CREATING, the
# targets refused DeleteGatewayTarget and the stack ended ROLLBACK_FAILED. The flow now waits for such async
# states before it deletes, deletes only this hook-up's own failed stack, and writes one attempt receipt.

# A failed create leaves one of these; only the hook-up's own stack in one of them is deleted (digest-approved).
CLEANUP_STATES = frozenset({"REVIEW_IN_PROGRESS", "ROLLBACK_FAILED", "ROLLBACK_COMPLETE"})
DRY_RUN = "DryRunOperationException"  # "the request would have succeeded": not an error
DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "UnauthorizedOperation",
                          "Client.UnauthorizedOperation", "UnauthorizedAccess"})
RECEIPT_TEXT_MAX = 500
RECEIPT_ITEMS_MAX = 50


class CleanupRefused(RuntimeError):
    """The stack to clean up is not this hook-up's own stack; nothing is deleted."""


class DoctorFailed(RuntimeError):
    """A real call to a deployed dependency failed after the stack completed."""


class IngestionPending(RuntimeError):
    """The Knowledge Base ingestion job has not ended yet; the ASL retries the Ingest state (bounded)."""


class IngestionFailed(RuntimeError):
    """The ingestion job ended without every source document indexed (or found no document at all)."""


INGESTION_RUNNING = frozenset({"STARTING", "IN_PROGRESS", "STOPPING"})


def ingestion_result(job: Mapping[str, Any]) -> dict[str, Any]:
    """A COMPLETE job that scanned at least one document and failed none, as receipt data; otherwise a typed error."""
    status, stats = job.get("status", ""), job.get("statistics") or {}
    summary = {"ingestion_job_id": job.get("ingestionJobId", ""), "status": status,
               "documents_scanned": int(stats.get("numberOfDocumentsScanned") or 0),
               "documents_indexed": int(stats.get("numberOfNewDocumentsIndexed") or 0)
               + int(stats.get("numberOfModifiedDocumentsIndexed") or 0),
               "documents_failed": int(stats.get("numberOfDocumentsFailed") or 0),
               "documents_deleted": int(stats.get("numberOfDocumentsDeleted") or 0)}
    if status in INGESTION_RUNNING:
        raise IngestionPending(f"ingestion job {summary['ingestion_job_id']} is {status}")
    reasons = "; ".join(job.get("failureReasons") or ())[:RECEIPT_TEXT_MAX]
    if status != "COMPLETE" or summary["documents_failed"] or not summary["documents_scanned"]:
        raise IngestionFailed(f"ingestion job {summary['ingestion_job_id']} {status}: {summary['documents_scanned']} "
                              f"scanned, {summary['documents_failed']} failed {reasons}".strip())
    return summary


class ProbeUnavailable(RuntimeError):
    """The flow cannot make this call (no token or no key row); the check is unknown, never passed."""


class ResourceRequirements(Protocol):
    """Port onto apps/console/infra/resource-requirements (track A): async states and catalog lines."""

    def async_states(self, resource_type: str) -> tuple[str, frozenset[str]] | None:
        """(status property, states in which a delete is refused), or None when the type has none."""

    def catalog_line(self, resource_type: str, action: str) -> str | None:
        """The IAM catalog line that would grant ``action`` for ``resource_type``, when the module knows it."""


class BuiltinRequirements:
    """shortcut: the one async type attempt 5 hit and no catalog lines; use the resource-requirements module once it merges."""

    ASYNC = {"AWS::BedrockAgentCore::GatewayTarget":
             ("Status", frozenset({"CREATING", "UPDATING", "DELETING", "SYNCHRONIZING"}))}

    def async_states(self, resource_type: str) -> tuple[str, frozenset[str]] | None:
        """Return the in-progress and done states for an asynchronous resource type."""
        return self.ASYNC.get(resource_type)

    def catalog_line(self, resource_type: str, action: str) -> str | None:
        """Return None: the built-in requirements have no IAM catalog to cite."""
        return None


def receipt_ref(use_case_ref: str, stage: str, attempt_seq: int) -> str:
    """Return the hook-up receipt reference for a use case, stage and attempt."""
    return f"hookup-receipt:{use_case_ref}:{stage}:{attempt_seq}"


def ingested_ref(use_case_ref: str, stage: str) -> str:
    """The stage Knowledge Base's last successful ingestion (one per stage, across attempts; DR26)."""
    return f"hookup-ingested:{use_case_ref}:{stage}"


def record_ingested(documents: MutableMapping, *, use_case_ref: str, stage: str, attributes: Mapping[str, Any]) -> None:
    """Store the ingested kit attributes for a use case and stage."""
    ref = ingested_ref(use_case_ref, stage)
    documents[ref] = WorkerDocument(document_ref=ref, attributes=dict(attributes))


def record_receipt(documents: MutableMapping, *, use_case_ref: str, stage: str, attempt_seq: int, kit_digest: str,
                   section: str, value: Any) -> None:
    """Set one section of the attempt receipt (one writer per run: the run's own task steps)."""
    ref = receipt_ref(use_case_ref, stage, attempt_seq)
    current = documents.get(ref)
    attributes = dict(current.attributes) if current is not None else {
        "use_case_ref": use_case_ref, "stage": stage, "attempt_seq": attempt_seq, "kit_digest": kit_digest}
    attributes[section] = value
    documents[ref] = WorkerDocument(document_ref=ref, attributes=attributes)


# What cleanup does with a failed attempt's stack: action, stack, status and what is pending.
class CleanupDecision(ImmutableSchema):
    action: Literal["delete", "wait", "settling", "gone", "left"]
    stack_id: str = ""
    status: str = ""
    pending: tuple[str, ...] = ()  # logical IDs still in an async state


def cleanup_decision(stack: Mapping[str, Any] | None, *, expected_name: str,
                     pending: tuple[str, ...] = ()) -> CleanupDecision:
    """What the guarded cleanup does next with this hook-up's stack (``None``: it does not exist)."""
    if stack is None or stack["StackStatus"] == "DELETE_COMPLETE":
        return CleanupDecision(action="gone", status="" if stack is None else "DELETE_COMPLETE")
    if stack["StackName"] != expected_name:
        raise CleanupRefused(f"stack {stack['StackName']} is not this hook-up's stack {expected_name}")
    status, stack_id = stack["StackStatus"], stack["StackId"]
    if status.endswith("_IN_PROGRESS") and status != "REVIEW_IN_PROGRESS":
        return CleanupDecision(action="settling", stack_id=stack_id, status=status)
    if status not in CLEANUP_STATES:
        return CleanupDecision(action="left", stack_id=stack_id, status=status)  # never a complete or updated stack
    if pending:
        return CleanupDecision(action="wait", stack_id=stack_id, status=status, pending=pending)
    return CleanupDecision(action="delete", stack_id=stack_id, status=status)


def resource_type_for(action: str, resource_types: Iterable[str]) -> str | None:
    """The stack resource type a CloudTrail action belongs to: same service, longest type name in the event name."""
    service, _, event = action.partition(":")
    candidates = sorted({kind for kind in resource_types
                         if kind.count("::") == 2 and kind.split("::")[1].lower() == service.replace("-", "")})
    named = sorted((kind for kind in candidates if kind.split("::")[2] in event), key=lambda kind: -len(kind))
    if named:
        return named[0]
    return candidates[0] if len(candidates) == 1 else None


def role_errors(events: Iterable[Mapping[str, Any]], *, role_arn: str, resource_types: Iterable[str],
                requirements: ResourceRequirements) -> list[dict[str, Any]]:
    """The CloudTrail events with an error code that ``role_arn`` made, mapped to a resource type and catalog line."""
    types, found = tuple(resource_types), []
    for event in events:
        record = json.loads(event["CloudTrailEvent"]) if "CloudTrailEvent" in event else dict(event)
        code = record.get("errorCode")
        issuer = ((record.get("userIdentity") or {}).get("sessionContext") or {}).get("sessionIssuer") or {}
        if not code or code == DRY_RUN or issuer.get("arn") != role_arn:
            continue
        # Lambda logs versioned event names (GetFunction20150331v2); the IAM action has no suffix.
        action = f"{record['eventSource'].split('.')[0]}:{re.sub(r'[0-9]{8}(v[0-9]+)?$', '', record['eventName'])}"
        kind = resource_type_for(action, types)
        found.append({"time": record.get("eventTime"), "action": action, "error_code": code,
                      "error_message": (record.get("errorMessage") or "")[:RECEIPT_TEXT_MAX],
                      "denied": code in DENIED_CODES, "resource_type": kind,
                      "catalog_line": requirements.catalog_line(kind, action) if kind else None})
    # Denials first: they are the missing permissions; not-found reads during a create are normal.
    return sorted(found, key=lambda item: (not item["denied"], item["time"] or "", item["action"]))[:RECEIPT_ITEMS_MAX]


def stack_failures(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The stack's *_FAILED resource events, oldest first, with CloudFormation's reason unchanged (truncated)."""
    failed = [{"time": str(item["Timestamp"]), "logical_id": item["LogicalResourceId"],
               "resource_type": item["ResourceType"], "status": item["ResourceStatus"],
               "reason": (item.get("ResourceStatusReason") or "")[:RECEIPT_TEXT_MAX]}
              for item in events if item.get("ResourceStatus", "").endswith("_FAILED")]
    return sorted(failed, key=lambda item: item["time"])[:RECEIPT_ITEMS_MAX]


# One named diagnostic check and its result.
class DoctorCheck(ImmutableSchema):
    name: str
    status: Literal["passed", "failed", "unknown"]
    detail: str = ""
    error_code: str | None = None


# The overall diagnostic status and its checks.
class DoctorReport(ImmutableSchema):
    status: Literal["passed", "failed", "incomplete"]
    checks: tuple[DoctorCheck, ...]


DOCTOR_CHECKS = ("stack", "agent", "memory", "knowledge-base", "model")
COMPLETE_STATES = frozenset({"CREATE_COMPLETE", "UPDATE_COMPLETE"})


def error_code(error: Exception) -> str:
    """Return an AWS error's code, or the exception class name."""
    response = getattr(error, "response", None)
    return (response or {}).get("Error", {}).get("Code") or type(error).__name__


def doctor(stack: Mapping[str, Any], probes: Mapping[str, Callable[[Mapping[str, str]], str]]) -> DoctorReport:
    """Stack status, then one call per dependency; a call the flow cannot make is unknown, never passed."""
    status = stack.get("StackStatus", "")
    checks = [DoctorCheck(name="stack", status="passed" if status in COMPLETE_STATES else "failed", detail=status)]
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs") or ()}
    for name in DOCTOR_CHECKS[1:]:
        probe = probes.get(name)
        if probe is None:
            checks.append(DoctorCheck(name=name, status="unknown", detail="no probe for this dependency"))
            continue
        try:
            checks.append(DoctorCheck(name=name, status="passed", detail=probe(outputs)[:RECEIPT_TEXT_MAX]))
        except ProbeUnavailable as gap:
            checks.append(DoctorCheck(name=name, status="unknown", detail=str(gap)[:RECEIPT_TEXT_MAX]))
        except Exception as error:  # every provider error is a typed failure in the receipt, message unchanged
            checks.append(DoctorCheck(name=name, status="failed", detail=str(error)[:RECEIPT_TEXT_MAX],
                                      error_code=error_code(error)))
    states = {check.status for check in checks}
    return DoctorReport(status="failed" if "failed" in states else "incomplete" if "unknown" in states else "passed",
                        checks=tuple(checks))


__all__ = [
    "REGISTRY_REFUSALS",
    "REGISTRY_RULE",
    "registry_deployed",
    "registry_result",
    "CLEANUP_STATES",
    "BuiltinRequirements",
    "CleanupDecision",
    "CleanupRefused",
    "DoctorCheck",
    "DoctorFailed",
    "DoctorReport",
    "INGESTION_RUNNING",
    "IngestionFailed",
    "IngestionPending",
    "ProbeUnavailable",
    "ResourceRequirements",
    "cleanup_decision",
    "doctor",
    "error_code",
    "ingested_ref",
    "record_ingested",
    "ingestion_result",
    "receipt_ref",
    "record_receipt",
    "resource_type_for",
    "role_errors",
    "stack_failures",
    "CREATE_TIME_ONLY_FILE",
    "FLOW_STEPS",
    "ApprovalExpired",
    "ApprovalMissing",
    "ApprovalTable",
    "KitDeclarations",
    "PreflightFailed",
    "PreflightReport",
    "SpokeMcpTarget",
    "StageApproval",
    "binding_state",
    "boundary_results",
    "change_set_results",
    "create_gateway_target_request",
    "create_quarantined_binding",
    "declaration_results",
    "execution_name",
    "key_results",
    "memory_readback_result",
    "memory_results",
    "clear_task_token",
    "guard_rules_result",
    "kit_guard_rules",
    "load_create_time_only",
    "park_for_reapproval",
    "pin_results",
    "preflight",
    "read_back",
    "reapprove",
    "record_approval",
    "require_approval",
    "resolved_cd_steps",
    "spoke_mcp_targets",
]
