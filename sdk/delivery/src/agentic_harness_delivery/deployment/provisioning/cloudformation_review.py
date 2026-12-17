"""Opt-in reviewed UPDATE adapter for one existing CloudFormation stack.

Version one accepts inline JSON templates with explicit, non-secret parameters.
Nested stacks, macros, custom resources and dynamically resolved configuration
fail closed. The legacy deployer remains compatible and is not used here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Self
from uuid import uuid4

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import LifecycleAction, PlanStep, ResourceKind
from agentic_harness_delivery.deployment.contracts.review import (
    DeploymentReviewReceipt,
    DeploymentTarget,
    PreviewEffect,
    ProviderPreview,
    ReviewReference,
    ReviewText,
)
from agentic_harness_delivery.deployment.integrations import AuthorizationContext
from agentic_harness_delivery.deployment.planning.review import (
    INPUTS_DIGEST_KEY,
    preview_digest,
    review_digest,
)


class CloudFormationInput(ImmutableSchema):
    """Explicit key/value input; secret values belong in unsupported owner paths."""

    key: ReviewText
    value: str


class CloudFormationReviewRequest(ImmutableSchema):
    """All provider inputs frozen before review; execution cannot supply overrides."""

    stack_name: ReviewText
    region: ReviewText
    template_body: str
    role_arn: ReviewText
    parameters: tuple[CloudFormationInput, ...] = Field(default=(), max_length=200)
    tags: tuple[CloudFormationInput, ...] = Field(default=(), max_length=50)
    capabilities: tuple[str, ...] = ()

    @model_validator(mode="after")
    def supported_inputs(self) -> Self:
        if len(self.template_body.encode()) > 51200:
            raise ValueError("reviewed adapter requires an inline template of at most 51,200 bytes")
        template = _template(self.template_body)
        if not re.fullmatch(r"arn:[^:]+:iam::[0-9]{12}:role/.+", self.role_arn):
            raise ValueError("reviewed adapter requires an explicit CloudFormation service role")
        for entries in (self.parameters, self.tags):
            if len(entries) != len({entry.key for entry in entries}):
                raise ValueError("CloudFormation input keys must be unique")
            if any("{{resolve:" in entry.value for entry in entries):
                raise ValueError("reviewed adapter does not support dynamic input references")
        if set(self.capabilities) - {"CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"}:
            raise ValueError("reviewed adapter does not support template expansion capabilities")
        if len(self.capabilities) != len(set(self.capabilities)):
            raise ValueError("capabilities must be unique")
        if {entry.key for entry in self.parameters} != set(template.get("Parameters", {})):
            raise ValueError("every template parameter must have an explicit reviewed value")
        validate_cloudformation_parameters(template.get("Parameters", {}), self.parameters)
        return self

    @property
    def digest(self) -> str:
        return review_digest(self.model_dump(mode="json"))


class CloudFormationReviewAdapter:
    """Provider mechanics and authenticated inspection; no approval authority."""

    adapter_id = "cloudformation-existing-stack-json-v1"

    def __init__(
        self,
        request: CloudFormationReviewRequest,
        target: DeploymentTarget,
        *,
        session: Any | None = None,
        record_preparation: Callable[[ReviewReference, str], None] | None = None,
    ) -> None:
        if target.provider != "aws" or target.regions != (request.region,):
            raise ValueError("CloudFormation review requires one explicit AWS region")
        role = request.role_arn.split(":", 5)
        if len(role) != 6 or target.scope_ref != f"aws:{role[1]}:{role[4]}":
            raise ValueError("service role must belong to the reviewed provider scope")
        self.request = request
        self.target = target
        self._session = session
        self._record_preparation = record_preparation

    def _client(self, service: str) -> Any:
        if self._session is None:
            import boto3

            self._session = boto3.Session()
        # Both clients come from the same injected session/credential source.
        return self._session.client(service, region_name=self.request.region)

    def observe_target(self) -> DeploymentTarget:
        identity = self._client("sts").get_caller_identity()
        arn = identity["Arn"]
        partition = arn.split(":", 5)[1]
        observed = DeploymentTarget(
            provider="aws",
            scope_ref=f"aws:{partition}:{identity['Account']}",
            environment=self.target.environment,
            regions=(self.request.region,),
            principal_ref=arn,
        )
        if observed != self.target:
            _reject("authenticated AWS session differs from the declared target")
        return observed

    def prepare(self, step: PlanStep, *, now: datetime) -> ProviderPreview:
        # Validate again before opening a provider port: model_copy() deliberately
        # bypasses Pydantic validation and must not bypass reviewed input checks.
        self.request.supported_inputs()
        self._validate_step(step)
        self.observe_target()
        baseline = self._baseline()
        cfn = self._client("cloudformation")
        name = f"aigp-review-{uuid4()}"
        if self._record_preparation is not None:
            # Persist exact ownership before the API can accept a request whose
            # response is lost. Journal failure prevents preparation writes.
            self._record_preparation(baseline, name)
        response = cfn.create_change_set(
            StackName=baseline.ref,
            ChangeSetName=name,
            ChangeSetType="UPDATE",
            ClientToken=name,
            Description=f"aigp-inputs:{self.request.digest}",
            TemplateBody=self.request.template_body,
            RoleARN=self.request.role_arn,
            Parameters=[
                {"ParameterKey": entry.key, "ParameterValue": entry.value}
                for entry in self.request.parameters
            ],
            Tags=[{"Key": entry.key, "Value": entry.value} for entry in self.request.tags],
            Capabilities=list(self.request.capabilities),
            IncludeNestedStacks=False,
            DisableValidation=False,
        )
        handle = response["Id"]
        self._validate_handle(handle, "changeSet")
        if response["StackId"] != baseline.ref:
            _reject("prepared change set belongs to another stack")
        from botocore.exceptions import WaiterError

        try:
            cfn.get_waiter("change_set_create_complete").wait(
                StackName=baseline.ref,
                ChangeSetName=handle,
                WaiterConfig={"Delay": 5, "MaxAttempts": 60},
            )
        except WaiterError:
            # Only a provider-confirmed empty change set can become a no-op.
            # Inspection below distinguishes it from all other preparation faults.
            pass
        preview = self._describe(step, handle, baseline, now=now)
        if self._baseline() != baseline:
            _reject("stack changed during change-set preparation")
        return preview

    def inspect(
        self, step: PlanStep, prepared: ProviderPreview, *, now: datetime
    ) -> ProviderPreview:
        self._validate_step(step)
        self.observe_target()
        if (
            prepared.target != self.target
            or prepared.adapter_id != self.adapter_id
            or prepared.inputs_digest != self.request.digest
            or prepared.step_id != step.step_id
            or prepared.resource_id != step.resource.resource_id
        ):
            _reject("preview does not belong to this adapter's exact inputs and step")
        return self._describe(step, prepared.execution_ref, self._baseline(), now=now)

    def execute_reviewed(
        self,
        step: PlanStep,
        prepared: ProviderPreview,
        context: AuthorizationContext,
        *,
        before_mutation: Callable[[], None],
    ) -> tuple[str, ...]:
        if (
            context.principal_arn != self.target.principal_ref
            or context.environment != self.target.environment
            or self.target.scope_ref.rsplit(":", 1)[1] != context.account_id
        ):
            _reject("execution context differs from reviewed CloudFormation target")
        observed = self.inspect(step, prepared, now=datetime.now(UTC))
        if preview_digest(observed) != preview_digest(prepared):
            _reject("reviewed CloudFormation operation or baseline changed")
        cfn = self._client("cloudformation")
        token = f"aigp-execute-{review_digest(prepared.model_dump(mode='json'))}"
        before_mutation()
        if not prepared.no_changes:
            cfn.execute_change_set(
                StackName=prepared.baseline.ref,
                ChangeSetName=prepared.execution_ref,
                ClientRequestToken=token,
            )
            cfn.get_waiter("stack_update_complete").wait(
                StackName=prepared.baseline.ref,
                WaiterConfig={"Delay": 20, "MaxAttempts": 120},
            )
        self._verify_applied(prepared.baseline.ref)
        return (prepared.baseline.ref,)

    def discard(self, prepared: ProviderPreview) -> bool:
        """Delete an unexecuted review; return False for provider execution history."""
        self.observe_target()
        if prepared.target != self.target or prepared.adapter_id != self.adapter_id:
            _reject("cleanup preview belongs to another target or adapter")
        self._validate_handle(prepared.execution_ref, "changeSet")
        self._validate_handle(prepared.baseline.ref, "stack")
        # Bind ownership to the provider-returned stack and request description.
        described = self._describe_for_handle(prepared.execution_ref, prepared.baseline.ref)
        if not _discardable(described):
            return False
        self._client("cloudformation").delete_change_set(
            StackName=prepared.baseline.ref, ChangeSetName=prepared.execution_ref
        )
        return True

    def discard_recorded(self, baseline: ReviewReference, change_set_name: str) -> bool:
        """Recover exact preparation ownership after a lost create response."""
        self.observe_target()
        self._validate_handle(baseline.ref, "stack")
        if not re.fullmatch(r"aigp-review-[a-f0-9-]{36}", change_set_name):
            raise ValueError("cleanup requires the exact recorded preparation name")
        cfn = self._client("cloudformation")
        described = cfn.describe_change_set(StackName=baseline.ref, ChangeSetName=change_set_name)
        if described["ChangeSetName"] != change_set_name:
            _reject("provider returned another recorded change-set name")
        handle = described["ChangeSetId"]
        described = self._describe_for_handle(handle, baseline.ref)
        if not _discardable(described):
            return False
        cfn.delete_change_set(StackName=baseline.ref, ChangeSetName=handle)
        return True

    def _validate_step(self, step: PlanStep) -> None:
        if (
            step.action is not LifecycleAction.DEPLOY
            or step.resource.kind is not ResourceKind.CLOUDFORMATION_STACK
            or step.resource.name != self.request.stack_name
            or step.resource.region != self.request.region
            or step.resource.metadata.get(INPUTS_DIGEST_KEY) != self.request.digest
        ):
            _reject("plan step does not bind the exact CloudFormation request")

    def _validate_handle(self, handle: str, kind: str) -> None:
        parts = handle.split(":", 5)
        scope = self.target.scope_ref.split(":")
        if (
            len(parts) != 6
            or parts[:5] != ["arn", scope[1], "cloudformation", self.request.region, scope[2]]
            or not parts[5].startswith(f"{kind}/")
        ):
            _reject("provider handle lies outside the reviewed account/region")
        if kind == "stack" and not parts[5].startswith(f"stack/{self.request.stack_name}/"):
            _reject("provider stack handle belongs to another stack name")

    def _baseline(self) -> ReviewReference:
        cfn = self._client("cloudformation")
        stacks = cfn.describe_stacks(StackName=self.request.stack_name)["Stacks"]
        if len(stacks) != 1:
            _reject("review requires exactly one existing stack")
        stack = stacks[0]
        handle = stack["StackId"]
        self._validate_handle(handle, "stack")
        if stack["StackStatus"] not in {
            "CREATE_COMPLETE",
            "UPDATE_COMPLETE",
            "UPDATE_ROLLBACK_COMPLETE",
            "IMPORT_COMPLETE",
        }:
            _reject("review requires a stable existing stack")
        body = cfn.get_template(StackName=handle, TemplateStage="Original")["TemplateBody"]
        template = _template(body)
        return ReviewReference(
            ref=handle,
            digest=review_digest({"stack": _json_dates(stack), "template": template}),
        )

    def _describe_for_handle(self, handle: str, stack_id: str) -> dict[str, Any]:
        self._validate_handle(handle, "changeSet")
        try:
            raw = describe_complete_change_set(
                self._client("cloudformation"), StackName=stack_id, ChangeSetName=handle
            )
        except ValueError as error:
            _reject(str(error))
        if (
            raw["ChangeSetId"] != handle
            or raw["StackId"] != stack_id
            or raw["Description"] != f"aigp-inputs:{self.request.digest}"
        ):
            _reject("provider change set does not match exact review ownership")
        return raw

    def _describe(
        self, step: PlanStep, handle: str, baseline: ReviewReference, *, now: datetime
    ) -> ProviderPreview:
        raw = self._describe_for_handle(handle, baseline.ref)
        no_changes = (
            raw["Status"] == "FAILED"
            and raw["ExecutionStatus"] == "UNAVAILABLE"
            and not raw["Changes"]
            and (
                "didn't contain changes" in raw.get("StatusReason", "")
                or "No updates are to be performed" in raw.get("StatusReason", "")
            )
        )
        if not no_changes and (raw["Status"], raw["ExecutionStatus"]) != (
            "CREATE_COMPLETE",
            "AVAILABLE",
        ):
            _reject("provider change set is not executable or a confirmed no-op")
        body = self._client("cloudformation").get_template(
            StackName=baseline.ref, ChangeSetName=handle, TemplateStage="Original"
        )["TemplateBody"]
        if _template(body) != _template(self.request.template_body):
            _reject("prepared change set contains another template")
        self._verify_inputs(raw)
        effects: list[PreviewEffect] = []
        gaps: list[str] = []
        for change in raw["Changes"]:
            resource = change.get("ResourceChange", {})
            action = {"Add": "add", "Modify": "modify", "Remove": "remove"}.get(
                resource.get("Action")
            )
            logical_id = resource.get("LogicalResourceId")
            replacement = resource.get("Replacement", "False")
            if (
                not action
                or not logical_id
                or replacement not in {"True", "False"}
                or resource.get("ResourceType", "").startswith(
                    ("Custom::", "AWS::CloudFormation::")
                )
                or any(
                    detail.get("Evaluation") == "Dynamic" for detail in resource.get("Details", [])
                )
            ):
                gaps.append("unresolved_or_unsupported_resource_effect")
                continue
            effects.append(
                PreviewEffect(
                    resource_ref=f"{baseline.ref}#{logical_id}",
                    action=action,
                    replacement=replacement == "True",
                )
            )
        return ProviderPreview(
            step_id=step.step_id,
            resource_id=step.resource.resource_id,
            target=self.target,
            adapter_id=self.adapter_id,
            inputs_digest=self.request.digest,
            execution_ref=handle,
            baseline=baseline,
            provider_evidence=ReviewReference(ref=handle, digest=review_digest(_json_dates(raw))),
            observed_at=now,
            effects=tuple(effects),
            coverage_gaps=tuple(dict.fromkeys(gaps)),
            no_changes=no_changes,
        )

    def _verify_inputs(self, raw: dict[str, Any]) -> None:
        if (
            sorted(raw.get("Capabilities", [])) != sorted(self.request.capabilities)
            or sorted(
                (p["ParameterKey"], p.get("ParameterValue")) for p in raw.get("Parameters", [])
            )
            != sorted((p.key, p.value) for p in self.request.parameters)
            or sorted((t["Key"], t["Value"]) for t in raw.get("Tags", []))
            != sorted((t.key, t.value) for t in self.request.tags)
        ):
            _reject("provider inputs differ from the immutable request")

    def _verify_applied(self, stack_id: str) -> None:
        cfn = self._client("cloudformation")
        stack = cfn.describe_stacks(StackName=stack_id)["Stacks"][0]
        body = cfn.get_template(StackName=stack_id, TemplateStage="Original")["TemplateBody"]
        if stack["StackId"] != stack_id or stack["StackStatus"] not in {
            "CREATE_COMPLETE",
            "UPDATE_COMPLETE",
            "UPDATE_ROLLBACK_COMPLETE",
        }:
            _reject("deployed stack did not reach a successful state")
        if (
            _template(body) != _template(self.request.template_body)
            or stack.get("RoleARN") != self.request.role_arn
        ):
            _reject("deployed template or service role differs from reviewed inputs")
        self._verify_inputs(stack)


class CloudFormationReviewedExecutor:
    """Compose the adapter's exact receipt handles with the existing DeploymentEngine."""

    def __init__(
        self, adapter: CloudFormationReviewAdapter, receipt: DeploymentReviewReceipt
    ) -> None:
        if len(receipt.previews) != 1 or receipt.intent.target != adapter.target:
            raise ValueError("initial CloudFormation adapter requires a one-stack receipt")
        self.adapter = adapter
        self.receipt = receipt

    def execute(self, step: PlanStep, context: AuthorizationContext) -> tuple[str, ...]:
        _reject("reviewed CloudFormation execution requires the engine mutation checkpoint")

    def execute_prepared(
        self,
        step: PlanStep,
        context: AuthorizationContext,
        *,
        before_mutation: Callable[[], None],
    ) -> tuple[str, ...]:
        return self.adapter.execute_reviewed(
            step,
            self.receipt.previews[0],
            context,
            before_mutation=before_mutation,
        )


def _template(body: str | dict[str, Any]) -> dict[str, Any]:
    template = json.loads(body, object_pairs_hook=_unique_object) if isinstance(body, str) else body
    if not isinstance(template, dict) or not isinstance(template.get("Resources"), dict):
        raise ValueError("reviewed adapter requires a JSON template with Resources")
    encoded = json.dumps(template, sort_keys=True, allow_nan=False)
    if any(
        marker in encoded
        for marker in ('"Transform"', '"Fn::Transform"', '"Fn::ForEach', "{{resolve:")
    ):
        raise ValueError("reviewed adapter does not support transforms or dynamic references")
    for resource in template["Resources"].values():
        kind = resource.get("Type", "")
        if not kind or kind.startswith(("Custom::", "AWS::CloudFormation::")):
            raise ValueError("reviewed adapter does not support custom resources or nested stacks")
    for parameter in template.get("Parameters", {}).values():
        if parameter.get("NoEcho") or "SSM::Parameter" in parameter.get("Type", ""):
            raise ValueError("reviewed adapter requires explicit non-secret parameter values")
    return template


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("reviewed JSON templates cannot contain duplicate object keys")
        value[key] = item
    return value


def validate_cloudformation_parameters(
    definitions: dict[str, Any], inputs: tuple[CloudFormationInput, ...]
) -> None:
    """Preflight explicit parameter constraints without resolving provider values.

    CloudFormation retains authoritative validation. Unsupported regex syntax
    fails locally rather than silently skipping an artifact ownership constraint.
    Errors identify the parameter and constraint without echoing its value.
    """
    for entry in inputs:
        if entry.key not in definitions:
            raise ValueError(f"parameter {entry.key} is not declared in the template")
        definition = definitions[entry.key]
        if not isinstance(definition, dict):
            raise ValueError(f"parameter {entry.key} requires a declaration object")
        kind = definition.get("Type")
        list_value = kind in {"CommaDelimitedList", "List<Number>"}
        values = entry.value.split(",") if list_value else [entry.value]
        if list_value:
            values = [value.strip() for value in values]
        if kind in {"Number", "List<Number>"}:
            numbers = [_parameter_number(value, entry.key) for value in values]
            for constraint, lower in (("MinValue", True), ("MaxValue", False)):
                if constraint in definition:
                    bound = _parameter_number(definition[constraint], entry.key)
                    if any(number < bound if lower else number > bound for number in numbers):
                        raise ValueError(f"parameter {entry.key} violates {constraint}")
        elif any(key in definition for key in ("MinValue", "MaxValue")):
            raise ValueError(f"parameter {entry.key} has unsupported numeric constraints")
        if "AllowedValues" in definition:
            allowed = definition["AllowedValues"]
            if not isinstance(allowed, list) or not allowed:
                raise ValueError(f"parameter {entry.key} has invalid AllowedValues")
            if kind in {"Number", "List<Number>"}:
                permitted = [_parameter_number(value, entry.key) for value in allowed]
                valid = all(number in permitted for number in numbers)
            else:
                valid = all(value in [str(item) for item in allowed] for value in values)
            if not valid:
                raise ValueError(f"parameter {entry.key} violates AllowedValues")
        if "AllowedPattern" in definition:
            if kind not in {"String", "CommaDelimitedList"}:
                raise ValueError(f"parameter {entry.key} has unsupported AllowedPattern")
            try:
                pattern = re.compile(definition["AllowedPattern"], flags=re.ASCII)
            except (TypeError, re.error) as error:
                raise ValueError(f"parameter {entry.key} has unsupported AllowedPattern") from error
            if any(pattern.fullmatch(value) is None for value in values):
                raise ValueError(f"parameter {entry.key} violates AllowedPattern")
        for constraint, lower in (("MinLength", True), ("MaxLength", False)):
            if constraint not in definition:
                continue
            bound = definition[constraint]
            if kind != "String" or type(bound) is not int or bound < 0:
                raise ValueError(f"parameter {entry.key} has unsupported {constraint}")
            if len(entry.value) < bound if lower else len(entry.value) > bound:
                raise ValueError(f"parameter {entry.key} violates {constraint}")


def _parameter_number(value: Any, key: str) -> Decimal:
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        number = Decimal(str(value))
        if not number.is_finite():
            raise InvalidOperation
    except InvalidOperation as error:
        raise ValueError(f"parameter {key} requires a finite Number") from error
    return number


def _json_dates(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, dict):
        return {key: _json_dates(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_dates(item) for item in value]
    return value


def describe_complete_change_set(
    cfn: Any, *, max_pages: int = 256, **identity: str
) -> dict[str, Any]:
    """Every change of a change set, with property values where CloudFormation returns them.

    Live np (2026-11-10): DescribeChangeSet with IncludePropertyValues returned 4 of 8 changes
    and no NextToken; it drops changes whose only details are dynamic re-evaluations. A digest
    over that view approves a partial change set. The plain view (paginated) is the complete
    list; a property-values entry replaces its plain twin; any disagreement raises ValueError.
    """

    def view(**extra: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        header: dict[str, Any] | None = None
        changes: list[dict[str, Any]] = []
        token: str | None = None
        seen: set[str] = set()
        for _ in range(max_pages):
            page = cfn.describe_change_set(
                **identity, **extra, **({"NextToken": token} if token is not None else {})
            )
            facts = {
                k: v for k, v in page.items() if k not in {"Changes", "NextToken", "ResponseMetadata"}
            }
            if header is not None and facts != header:
                raise ValueError("provider change-set facts changed during pagination")
            header = facts
            changes.extend(page.get("Changes", []))
            token = page.get("NextToken")
            if token is None:
                return header, changes
            if token in seen:
                raise ValueError("provider repeated a change-set pagination token")
            seen.add(token)
        raise ValueError("provider change-set pagination exceeded the review bound")

    def key(change: dict[str, Any]) -> tuple[Any, ...]:
        resource = change.get("ResourceChange", {})
        return change.get("Type"), resource.get("LogicalResourceId"), resource.get("Action")

    header, plain = view()
    detailed_header, detailed = view(IncludePropertyValues=True)
    plain_keys = [key(change) for change in plain]
    detailed_by_key = {key(change): change for change in detailed}
    if (
        detailed_header != header
        or len(set(plain_keys)) != len(plain_keys)
        or len(detailed_by_key) != len(detailed)
        or not set(detailed_by_key) <= set(plain_keys)
    ):
        raise ValueError("change-set property values disagree with the complete change list")
    return {**header, "Changes": [detailed_by_key.get(key(c), c) for c in plain]}


def _reject(message: str) -> None:
    raise StepError(message, "prepare and approve a new supported CloudFormation review")


def _discardable(described: dict[str, Any]) -> bool:
    status = described["ExecutionStatus"]
    if status in {"EXECUTE_COMPLETE", "EXECUTE_FAILED"}:
        # Completed change sets cannot be deleted. Preserve completed and
        # failed execution history without claiming the record is absent.
        return False
    if status not in {"AVAILABLE", "UNAVAILABLE", "OBSOLETE"}:
        _reject("cannot discard an executing or unknown change-set state")
    return True


__all__ = [
    "CloudFormationInput",
    "CloudFormationReviewAdapter",
    "CloudFormationReviewedExecutor",
    "CloudFormationReviewRequest",
    "describe_complete_change_set",
    "validate_cloudformation_parameters",
]
