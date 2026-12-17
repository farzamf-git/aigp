"""The Control provisioning flow's task Lambda (T8.13): plan a use case's binding stack and park its change set.

``plan`` reads the approved use-case record and the pinned binding template (the versionId and SHA-256 the live-state
register records, PinnedReader) and returns the change-set request for ``aigp-np-uc-<id>``; any other versionId is
refused and both are named. ``review`` refuses what use_case_binding.plan_refusals refuses and otherwise stores the
change set's digest (plan_digest: its Changes, values and template) with the flow's task token, so the Controller approves that exact digest (``approve_plan``)
before the state machine executes it. The state machine runs the CloudFormation calls (the hook-up flow's shape).
``read_back`` (T8.13b) runs once the stack is CREATE_COMPLETE or UPDATE_COMPLETE: it reads the stack, its resources
and their tags back, checks each planned logical ID's type and the pinned template's tags, and writes the receipt
(kind binding_receipts, keyed by record version). Only a clean read-back writes PROVISIONED; a mismatch writes a
NOT_PROVISIONED receipt and fails the step with the AWS values verbatim (the hook-up read_back's fail-closed rule).
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any

from agentic_harness.core.clock import Clock, SystemClock
from aigp_console_api.contracts import utc_now
from aigp_console_api.onboarding import model_route
from aigp_console_api.onboarding import use_case_binding as binding
from aigp_console_api.onboarding.hookup_lambda import PinnedReader, S3Pin
from aigp_console_api.use_case_registry import BindingPlan, BindingReceipt, version_key


class TemplateNotPinned(ValueError):
    """The requested binding template version is not the pinned one."""


class RecordNotApproved(ValueError):
    """The use case has no approved record at the requested version."""


class PlanRefused(ValueError):
    """The binding change set does something the plan refuses (removal, replacement, client change)."""


class ReadBackMismatch(RuntimeError):
    """The provisioned stack differs from the approved plan; the record stays NOT_PROVISIONED."""


@dataclass
class Deps:
    """The stores, readers and clients the provisioning steps use, injected so tests pass fakes."""
    records: Mapping[str, Any]  # use_case_registry.UseCaseRecord by id: the approved heads
    plans: MutableMapping[str, BindingPlan]
    reader: PinnedReader
    template_pin: Mapping[str, str]  # S3Pin of the rendered use-case-binding template
    platform: Mapping[str, str]  # the platform outputs and Control values the template takes
    environment: str
    receipts: MutableMapping[str, BindingReceipt] = field(default_factory=dict)
    stacks: Any = None  # cloudformation client: DescribeStacks, DescribeStackResources
    tags: Callable[[str, str, str], Mapping[str, str]] | None = None  # (type, physical id, stack id) -> live tags
    bedrock: Any = None  # bedrock client: the model route's tagged application profile (T10.12)
    approvals: Any = None  # hookup_flow.ApprovalTable: the Console's model-route step approvals; None refuses them
    clock: Clock = field(default_factory=SystemClock)


def changes_digest(changes: list[Mapping[str, Any]]) -> str:
    """host.py's change-set digest (effects_sha256) form, so the Controller approves the same value."""
    return "sha256:" + hashlib.sha256(json.dumps(changes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def plan_digest(change_set: Mapping[str, Any], template_sha256: str) -> str:
    """The digest the Controller approves: the change set's Changes plus the values they carry (stack name,
    Parameters, Tags) and the pinned template's SHA-256, so two plans with different values never share a digest
    (a create-time change set's Changes name only resource types, the same for every use case)."""
    return changes_digest([{"StackName": change_set.get("StackName"), "Parameters": change_set.get("Parameters") or [],
                            "Tags": change_set.get("Tags") or [], "TemplateSha256": template_sha256,
                            "Changes": change_set.get("Changes") or []}])


def step_plan(event: Mapping[str, Any], deps: Deps) -> dict:
    """Return the change-set request for the use case's binding stack from the pinned template."""
    event = {**(event.get("input") or {}), **event}  # the state machine passes the execution input whole
    pin = S3Pin.model_validate(deps.template_pin)
    requested = event.get("template_version_id", pin.version_id)
    if requested != pin.version_id:
        raise TemplateNotPinned(f"template versionId {requested} is not the pinned {pin.version_id}")
    use_case_id, version = event["use_case_id"], int(event["version"])
    record = deps.records.get(use_case_id)
    if record is None or record.status != "approved" or record.version != version:
        raise RecordNotApproved(f"{use_case_id}@{version} is not the approved record")
    body = json.loads(deps.reader.read(pin.model_dump()))
    values = binding.parameters(record.use_case, environment=deps.environment, prefixes=dict(record.resource_prefixes),
                                budget_roles=list(record.budget_role_names), platform=dict(deps.platform), body=body)
    attempt = int(event.get("attempt", 1))  # a retried failed version gets a fresh change set name (admin_routes)
    change_set = f"uc-{use_case_id}-v{version}" + (f"-a{attempt}" if attempt > 1 else "")
    return {"stack_name": binding.stack_name(use_case_id), "change_set_name": change_set,
            "template_url": f"https://{pin.bucket}.s3.amazonaws.com/{pin.key}?versionId={pin.version_id}",
            "parameters": [{"ParameterKey": key, "ParameterValue": value} for key, value in sorted(values.items())],
            "tags": binding.stack_tags(deps.environment)}


def step_review(event: Mapping[str, Any], deps: Deps) -> dict:
    """Refuse a change set plan_refusals refuses; otherwise park its digest with the task token."""
    changes = list(event["change_set"].get("Changes") or [])
    refusals = binding.plan_refusals(changes)
    if refusals:
        raise PlanRefused("; ".join(refusals)[:4000])
    change_set, template_sha256 = event["change_set"], deps.template_pin["sha256"]
    plan = BindingPlan(use_case_id=event["use_case_id"], version=int(event["version"]),
                       change_set_id=change_set["ChangeSetId"], digest=plan_digest(change_set, template_sha256),
                       stack_name=change_set["StackName"], parameters=tuple(change_set.get("Parameters") or []),
                       tags=tuple(change_set.get("Tags") or []), template_sha256=template_sha256,
                       changes=tuple(changes), task_token=event["task_token"])
    deps.plans[plan.use_case_id] = plan
    return {"digest": plan.digest}


def approve_plan(plans: Mapping[str, BindingPlan], use_case_id: str, digest: str) -> BindingPlan:
    """The plan the Controller approves: only the exact digest it was shown (the Console route sends the token)."""
    plan = plans.get(use_case_id)
    if plan is None or plan.digest != digest:
        raise PlanRefused(f"{use_case_id}: no pending binding change set with digest {digest}")
    return plan


def planned_tags(body: Mapping[str, Any], logical_id: str, parameters: Mapping[str, str]) -> dict[str, str]:
    """The pinned template's tags of one resource, with each Ref to a parameter resolved; any other form fails closed."""
    tags = ((body.get("Resources") or {}).get(logical_id) or {}).get("Properties", {}).get("Tags") or []
    items = tags.items() if isinstance(tags, dict) else ((tag["Key"], tag["Value"]) for tag in tags)
    resolved = {}
    for key, value in items:
        if isinstance(value, dict) and set(value) == {"Ref"} and value["Ref"] in parameters:
            value = parameters[value["Ref"]]
        if not isinstance(value, str):
            raise ReadBackMismatch(f"{logical_id}: tag {key} has an unresolvable planned value {value!r}")
        resolved[key] = value
    return resolved


def step_read_back(event: Mapping[str, Any], deps: Deps) -> dict:
    """Read the stack back, check it against the plan and write the binding receipt."""
    use_case_id, version = event["use_case_id"], int(event["version"])
    plan, approval = deps.plans.get(use_case_id), event.get("approval") or {}
    if plan is None or plan.version != version or approval.get("digest") != plan.digest:
        raise ReadBackMismatch(f"{use_case_id}@{version}: no approved binding plan with digest {approval.get('digest')}")
    parameters = {item["ParameterKey"]: item["ParameterValue"] for item in event.get("parameters") or []}
    body = json.loads(deps.reader.read(dict(deps.template_pin)))
    name = binding.stack_name(use_case_id)
    stack = deps.stacks.describe_stacks(StackName=name)["Stacks"][0]
    # shortcut: DescribeStackResources returns up to 100 resources; the binding has 16. Page with ListStackResources past 100.
    resources = deps.stacks.describe_stack_resources(StackName=name)["StackResources"]
    found = {item["LogicalResourceId"]: item for item in resources}
    mismatches = [] if stack["StackStatus"] in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} else [
        f"{name}: StackStatus {stack['StackStatus']} ({stack.get('StackStatusReason', '')})"]
    for change in plan.changes:
        planned = change.get("ResourceChange") or {}
        logical, kind = planned.get("LogicalResourceId"), planned.get("ResourceType")
        live = found.get(logical)
        if live is None:
            mismatches.append(f"{logical}: planned {kind}, not in stack {name}")
            continue
        if live["ResourceType"] != kind or not live["ResourceStatus"].endswith("_COMPLETE"):
            mismatches.append(f"{logical} ({live['PhysicalResourceId']}): {live['ResourceType']} "
                              f"{live['ResourceStatus']}, planned {kind}")
            continue
        expected = planned_tags(body, logical, parameters)
        actual = dict(deps.tags(kind, live["PhysicalResourceId"], stack["StackId"])) if expected else {}
        wrong = {key: actual.get(key) for key, value in expected.items() if actual.get(key) != value}
        if wrong:
            mismatches.append(f"{logical} ({live['PhysicalResourceId']}): live tags {wrong}, planned "
                              f"{ {key: expected[key] for key in wrong} }")
    receipt = BindingReceipt(
        use_case_id=use_case_id, version=version, status="NOT_PROVISIONED" if mismatches else "PROVISIONED",
        template=dict(deps.template_pin), change_set_id=plan.change_set_id, digest=plan.digest,
        approved_by=str(approval.get("approved_by") or ""), stack_id=stack["StackId"],
        stack_status=stack["StackStatus"], resources=tuple(json.loads(json.dumps(resources, default=str))),
        outputs={item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs") or []},
        mismatches=tuple(mismatches), checked_at=utc_now())
    key = version_key(use_case_id, version)
    deps.receipts[key] = receipt
    if mismatches:
        raise ReadBackMismatch("; ".join(mismatches)[:4000])
    return {"status": receipt.status, "receipt": key}


STEPS: Mapping[str, Callable[[Mapping[str, Any], Deps], dict]] = {"plan": step_plan, "review": step_review,
                                                                   "read_back": step_read_back,
                                                                   **model_route.PROVISIONING_STEPS}


def dispatch(event: Mapping[str, Any], deps: Deps) -> dict:
    """Run the step the event names; an unknown step raises ValueError."""
    step = STEPS.get(event.get("step", ""))
    if step is None:
        raise ValueError(f"unknown provisioning step {event.get('step')!r}")
    return step(event, deps)


def aws_tags(client) -> Callable[[str, str, str], dict[str, str]]:  # pragma: no cover - AWS wiring, live rung
    """Live tags of one binding resource by its CloudFormation type (one read-only list call); no reader fails closed."""
    def arn(stack_id: str, service: str, path: str) -> str:
        _, partition, _, region, account = stack_id.split(":")[:5]
        return f"arn:{partition}:{service}:{region}:{account}:{path}"

    def pairs(items, key="Key", value="Value") -> dict[str, str]:
        return {item[key]: item[value] for item in items}

    readers = {
        "AWS::KMS::Key": lambda pid, sid: pairs(client("kms").list_resource_tags(KeyId=pid, Limit=50)["Tags"],
                                                "TagKey", "TagValue"),
        "AWS::IAM::Role": lambda pid, sid: pairs(client("iam").list_role_tags(RoleName=pid)["Tags"]),
        "AWS::ECR::Repository": lambda pid, sid: pairs(client("ecr").list_tags_for_resource(
            resourceArn=arn(sid, "ecr", f"repository/{pid}"))["tags"]),
        "AWS::DynamoDB::Table": lambda pid, sid: pairs(client("dynamodb").list_tags_of_resource(
            ResourceArn=arn(sid, "dynamodb", f"table/{pid}"))["Tags"]),
        "AWS::Bedrock::ApplicationInferenceProfile": lambda pid, sid: pairs(
            client("bedrock").list_tags_for_resource(resourceARN=pid)["tags"], "key", "value"),
        "AWS::BedrockAgentCore::OAuth2CredentialProvider": lambda pid, sid: dict(
            client("bedrock-agentcore-control").list_tags_for_resource(resourceArn=pid if pid.startswith("arn:") else arn(
                sid, "bedrock-agentcore", f"token-vault/default/oauth2credentialprovider/{pid}"))["tags"]),
    }

    def tags(resource_type: str, physical_id: str, stack_id: str) -> dict[str, str]:
        if resource_type not in readers:
            raise ReadBackMismatch(f"no tag reader for planned tagged type {resource_type} ({physical_id})")
        return readers[resource_type](physical_id, stack_id)
    return tags


def deps_from_environment(environ=None) -> Deps:  # pragma: no cover - AWS wiring, exercised in the live rung
    """Build Deps from the Lambda environment (boto3 imported lazily)."""
    import boto3

    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.onboarding.hookup_flow import ApprovalTable
    from aigp_console_api.providers.aws.state import DynamoModelMap
    from aigp_console_api.use_case_registry import UseCaseRecord

    def client(service: str):
        return boto3.client(service, region_name=region, config=config)

    environ = os.environ if environ is None else environ
    config = sdk_config(connect_timeout=2, read_timeout=10, total_max_attempts=2)
    region = environ["AWS_REGION"]
    dynamodb = boto3.resource("dynamodb", region_name=region, config=config)
    table = dynamodb.Table(environ["AIGP_PROVISIONING_CONSOLE_STATE_TABLE"])
    return Deps(records=DynamoModelMap(table, kind="use_cases", model=UseCaseRecord),
                plans=DynamoModelMap(table, kind="binding_plans", model=BindingPlan),
                reader=PinnedReader(boto3.client("s3", region_name=region, config=config)),
                template_pin=json.loads(environ["AIGP_BINDING_TEMPLATE_PIN"]),
                platform=json.loads(environ["AIGP_BINDING_PLATFORM"]),
                environment=environ["AIGP_BINDING_ENVIRONMENT"],
                receipts=DynamoModelMap(table, kind="binding_receipts", model=BindingReceipt),
                stacks=client("cloudformation"), tags=aws_tags(client), bedrock=client("bedrock"),
                approvals=ApprovalTable(dynamodb.Table(environ["AIGP_HOOKUP_APPROVAL_TABLE"])))


def handler(event, _context):  # pragma: no cover - thin Lambda entry point
    """Lambda entry point: dispatch with Deps from the environment."""
    return dispatch(event, deps_from_environment())


__all__ = ["BindingPlan", "BindingReceipt", "Deps", "PlanRefused", "ReadBackMismatch", "RecordNotApproved", "STEPS",
           "TemplateNotPinned", "approve_plan", "aws_tags", "changes_digest", "dispatch", "plan_digest", "handler", "planned_tags"]
