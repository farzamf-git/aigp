"""CloudFormation review/execute boundary, pagination, and applied-state checks."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.exceptions import ClientError, WaiterError
from botocore.stub import Stubber

from agentic_harness_delivery.deployment import (
    DeploymentReviewIntent,
    DeploymentReviewReceipt,
    DeploymentTarget,
    PreviewEffect,
    ResourceInventory,
    ResourceKind,
    ResourceRef,
    ReviewReference,
    StepError,
    bind_review_intent,
    bind_review_receipt,
    build_deployment_plan,
    plan_digest,
)
from agentic_harness_delivery.deployment.cloudformation import CloudFormationDeployer
from agentic_harness_delivery.deployment.planning.review import INPUTS_DIGEST_KEY, preview_digest
from agentic_harness_delivery.deployment.provisioning.cloudformation import (
    CloudFormationInput,
    CloudFormationReviewAdapter,
    CloudFormationReviewedExecutor,
    CloudFormationReviewRequest,
)
from agentic_harness_testing.aws_shapes import shaped

from .test_deployment_review import ARN, CONTEXT, Ports

NOW = datetime.now(UTC)
ROLE = "arn:aws:iam::123456789012:role/cloudformation"
STACK = "arn:aws:cloudformation:us-west-2:123456789012:stack/example/stack-id"
CHANGE_SET = "arn:aws:cloudformation:us-west-2:123456789012:changeSet/aigp-review/change-id"
TEMPLATE = json.dumps({"Resources": {"Bucket": {"Type": "AWS::S3::Bucket"}}})
OLD_TEMPLATE = json.dumps(
    {
        "Resources": {
            "Bucket": {
                "Type": "AWS::S3::Bucket",
                "Properties": {"VersioningConfiguration": {"Status": "Enabled"}},
            }
        }
    }
)
TARGET = DeploymentTarget(
    provider="aws",
    scope_ref="aws:aws:123456789012",
    environment="test",
    regions=("us-west-2",),
    principal_ref=ARN,
)


class Waiter:
    """CloudFormation waiter that records the wait and fails a FAILED change set."""

    def __init__(self, cfn, name):
        self.cfn = cfn
        self.name = name

    def wait(self, **kwargs):
        """Record the wait; raise WaiterError when the change set failed."""
        self.cfn.calls.append((self.name, kwargs))
        if self.name == "change_set_create_complete" and self.cfn.raw["Status"] == "FAILED":
            raise WaiterError(name=self.name, reason="failed", last_response=self.cfn.raw)


@shaped("cloudformation")
class CloudFormation:
    """Shape-checked fake CloudFormation client holding one stack and its change set."""

    def __init__(self, request):
        self.request = request
        self.calls = []
        self.body = OLD_TEMPLATE
        self.stack = {
            "StackId": STACK,
            "StackName": "example",
            "StackStatus": "UPDATE_COMPLETE",
            "CreationTime": NOW - timedelta(days=1),
            "LastUpdatedTime": NOW - timedelta(hours=1),
            "RoleARN": ROLE,
            "Parameters": [],
            "Tags": [],
            "Capabilities": [],
        }
        self.raw = {
            "StackId": STACK,
            "StackName": "example",
            "ChangeSetId": CHANGE_SET,
            "ChangeSetName": "aigp-review",
            "Description": f"aigp-inputs:{request.digest}",
            "Status": "CREATE_COMPLETE",
            "ExecutionStatus": "AVAILABLE",
            "CreationTime": NOW,
            "Parameters": [],
            "Tags": [],
            "Capabilities": [],
            "Changes": [
                {
                    "Type": "Resource",
                    "ResourceChange": {
                        "LogicalResourceId": "Bucket",
                        "ResourceType": "AWS::S3::Bucket",
                        "Action": "Modify",
                        "Replacement": "False",
                    },
                }
            ],
        }
        self.pages = None
        self.error = None
        self.apply_wrong_template = False

    def describe_stacks(self, **kwargs):
        self.calls.append(("describe_stacks", kwargs))
        if self.error:
            raise self.error
        return {"Stacks": [dict(self.stack)]}

    def get_template(self, **kwargs):
        self.calls.append(("get_template", kwargs))
        return {
            "TemplateBody": self.request.template_body if "ChangeSetName" in kwargs else self.body
        }

    def create_change_set(self, **kwargs):
        self.calls.append(("create_change_set", kwargs))
        self.raw["ChangeSetName"] = kwargs["ChangeSetName"]
        return {"Id": CHANGE_SET, "StackId": STACK}

    def describe_change_set(self, **kwargs):
        self.calls.append(("describe_change_set", kwargs))
        if self.pages:
            return self.pages[int(kwargs.get("NextToken", "0"))]
        return dict(self.raw)

    def get_waiter(self, name):
        return Waiter(self, name)

    def execute_change_set(self, **kwargs):
        self.calls.append(("execute_change_set", kwargs))
        self.raw["ExecutionStatus"] = "EXECUTE_COMPLETE"
        self.body = OLD_TEMPLATE if self.apply_wrong_template else self.request.template_body

    def delete_change_set(self, **kwargs):
        self.calls.append(("delete_change_set", kwargs))


@shaped("sts")
class Session:
    """Fake boto3 session: returns itself for STS and the fake CloudFormation otherwise."""

    def __init__(self, cfn):
        self.cfn = cfn
        self.identity = {"Arn": ARN, "Account": "123456789012", "UserId": "deployer"}
        self.services = []

    def client(self, service, *, region_name):
        """Record the requested service and Region and return the matching fake."""
        self.services.append((service, region_name))
        return self if service == "sts" else self.cfn

    def get_caller_identity(self):
        return self.identity


def setup():
    """A review request, fakes, the review adapter and the deploy step for one stack."""
    request = CloudFormationReviewRequest(
        stack_name="example",
        region="us-west-2",
        template_body=TEMPLATE,
        role_arn=ROLE,
    )
    cfn = CloudFormation(request)
    session = Session(cfn)
    adapter = CloudFormationReviewAdapter(request, TARGET, session=session)
    resource = ResourceRef(
        resource_id="stack",
        kind=ResourceKind.CLOUDFORMATION_STACK,
        name="example",
        region="us-west-2",
        metadata={INPUTS_DIGEST_KEY: request.digest},
    )
    plan = build_deployment_plan(ResourceInventory(application_id="example", resources=(resource,)))
    return request, cfn, session, adapter, plan.steps[0]


def receipt_for(step, preview):
    """A review receipt binding `preview` to the step's reviewed plan."""
    reference = ReviewReference(ref="release:immutable@1", digest="a" * 64)
    plain = build_deployment_plan(
        ResourceInventory(application_id="example", resources=(step.resource,))
    )
    intent = DeploymentReviewIntent(
        release=reference,
        target=TARGET,
        verification=reference,
        recovery=reference,
    )
    plan = bind_review_intent(plain, intent)
    receipt = DeploymentReviewReceipt(
        receipt_id="review:cfn",
        intent_plan_digest=plan_digest(plan),
        application_id=plan.application_id,
        intent=intent,
        previews=(preview,),
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=30),
    )
    return bind_review_receipt(plan, receipt, now=NOW), receipt


def test_prepare_never_executes_and_engine_uses_exact_prepared_handle():
    request, cfn, session, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    assert not any(name == "execute_change_set" for name, _ in cfn.calls)
    call = next(kwargs for name, kwargs in cfn.calls if name == "create_change_set")
    assert call["ChangeSetType"] == "UPDATE"
    assert call["RoleARN"] == ROLE and call["DisableValidation"] is False
    assert call["TemplateBody"] == request.template_body
    assert preview.effects == (
        PreviewEffect(
            resource_ref=f"{STACK}#Bucket",
            action="modify",
            replacement=False,
        ),
    )
    plan, receipt = receipt_for(step, preview)
    ports = Ports(plan, receipt)
    executor = CloudFormationReviewedExecutor(adapter, receipt)
    engine = ports.engine(executor=executor, preview=adapter)
    assert engine.execute(plan, CONTEXT).status == "succeeded"
    execute = [kwargs for name, kwargs in cfn.calls if name == "execute_change_set"]
    assert len(execute) == 1 and execute[0]["ChangeSetName"] == preview.execution_ref
    assert execute[0]["StackName"] == STACK
    assert len([name for name, _ in cfn.calls if name == "create_change_set"]) == 1
    assert {region for _, region in session.services} == {"us-west-2"}


def test_provider_confirmed_noop_still_checks_applied_state_without_execute():
    _, cfn, _, adapter, step = setup()
    cfn.body = TEMPLATE
    cfn.raw.update(
        Status="FAILED",
        ExecutionStatus="UNAVAILABLE",
        Changes=[],
        StatusReason="The submitted information didn't contain changes.",
    )
    preview = adapter.prepare(step, now=NOW)
    assert preview.no_changes and not preview.effects
    adapter.execute_reviewed(step, preview, CONTEXT, before_mutation=lambda: None)
    assert not any(name == "execute_change_set" for name, _ in cfn.calls)


@pytest.mark.parametrize(
    "status,execution",
    [
        ("FAILED", "UNAVAILABLE"),
        ("CREATE_COMPLETE", "OBSOLETE"),
        ("CREATE_IN_PROGRESS", "UNAVAILABLE"),
    ],
)
def test_unready_or_failed_change_sets_never_become_passing_previews(status, execution):
    _, cfn, _, adapter, step = setup()
    cfn.raw.update(Status=status, ExecutionStatus=execution, StatusReason="access denied")
    with pytest.raises(StepError, match="not executable"):
        adapter.prepare(step, now=NOW)
    assert not any(name == "execute_change_set" for name, _ in cfn.calls)


def test_baseline_drift_blocks_execution_without_recreating_change_set():
    _, cfn, _, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    cfn.stack["LastUpdatedTime"] = NOW
    assert preview_digest(adapter.inspect(step, preview, now=NOW)) != preview_digest(preview)
    with pytest.raises(StepError, match="baseline changed"):
        adapter.execute_reviewed(step, preview, CONTEXT, before_mutation=lambda: None)
    assert not any(name == "execute_change_set" for name, _ in cfn.calls)


def test_wrong_authenticated_account_fails_before_preparation_writes():
    _, cfn, session, adapter, step = setup()
    session.identity = {"Arn": "arn:aws:iam::999999999999:role/deployer", "Account": "999999999999"}
    with pytest.raises(StepError, match="authenticated AWS"):
        adapter.prepare(step, now=NOW)
    assert cfn.calls == []


@pytest.mark.parametrize(
    "message,code",
    [
        ("not authorized", "AccessDenied"),
        ("request throttled", "Throttling"),
        ("Stack with id example does not exist", "ValidationError"),
    ],
)
def test_existing_stack_review_propagates_inspection_errors(message, code):
    _, cfn, _, adapter, step = setup()
    cfn.error = ClientError({"Error": {"Code": code, "Message": message}}, "DescribeStacks")
    with pytest.raises(ClientError):
        adapter.prepare(step, now=NOW)
    assert not any(name == "create_change_set" for name, _ in cfn.calls)


def test_legacy_deployer_only_treats_confirmed_absence_as_missing():
    _, cfn, session, _, _ = setup()
    deployer = CloudFormationDeployer("us-west-2", client_factory=lambda _region: session.cfn)
    cfn.error = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "DescribeStacks"
    )
    with pytest.raises(ClientError):
        deployer.deploy("example", template_body=TEMPLATE)
    assert not any(name == "create_change_set" for name, _ in cfn.calls)
    cfn.error = ClientError(
        {"Error": {"Code": "ValidationError", "Message": "Stack example does not exist"}},
        "DescribeStacks",
    )
    assert not deployer._stack_exists("example")


def test_all_pages_are_included_in_provider_evidence():
    _, cfn, _, adapter, step = setup()
    first = {**cfn.raw, "NextToken": "1"}
    second = {
        **cfn.raw,
        "Changes": [
            {
                "Type": "Resource",
                "ResourceChange": {
                    "LogicalResourceId": "Other",
                    "ResourceType": "AWS::S3::Bucket",
                    "Action": "Remove",
                },
            }
        ],
    }
    cfn.pages = [first, second]
    preview = adapter.prepare(step, now=NOW)
    # Both views are paginated: the plain view is the complete list, the property view adds values.
    assert [
        (kwargs.get("IncludePropertyValues", False), kwargs.get("NextToken"))
        for name, kwargs in cfn.calls
        if name == "describe_change_set"
    ] == [(False, None), (False, "1"), (True, None), (True, "1")]
    assert [effect.action for effect in preview.effects] == ["modify", "remove"]
    with pytest.raises(StepError, match="removals"):
        receipt_for(step, preview)


def _property_view_drops(cfn, dropped):
    describe = cfn.describe_change_set

    def view(**kwargs):
        raw = describe(**kwargs)
        if kwargs.get("IncludePropertyValues"):
            return raw
        return {**raw, "Changes": [*raw["Changes"], dropped]}

    cfn.describe_change_set = view


def test_change_dropped_by_the_property_view_stays_in_the_review_and_fails_closed():
    # Live np 2026-11-10: the property view omitted dynamic re-evaluations the plain view lists.
    _, cfn, _, adapter, step = setup()
    _property_view_drops(cfn, {
        "Type": "Resource",
        "ResourceChange": {
            "LogicalResourceId": "UnchangedPermission",
            "ResourceType": "AWS::Lambda::Permission",
            "Action": "Modify",
            "Replacement": "Conditional",
            "Details": [{"Evaluation": "Dynamic"}],
        },
    })
    preview = adapter.prepare(step, now=NOW)
    assert preview.coverage_gaps == ("unresolved_or_unsupported_resource_effect",)
    with pytest.raises(StepError):
        receipt_for(step, preview)


def test_digest_covers_every_change_when_property_values_drop_some():
    _, cfn, _, adapter, step = setup()
    partial = adapter.prepare(step, now=NOW)
    _property_view_drops(cfn, {
        "Type": "Resource",
        "ResourceChange": {
            "LogicalResourceId": "Key",
            "ResourceType": "AWS::KMS::Key",
            "Action": "Modify",
            "Replacement": "False",
        },
    })
    preview = adapter.prepare(step, now=NOW)
    assert [effect.resource_ref for effect in preview.effects] == [f"{STACK}#Bucket", f"{STACK}#Key"]
    assert preview.provider_evidence.digest != partial.provider_evidence.digest


def test_property_view_naming_a_change_the_complete_list_lacks_fails_closed():
    _, cfn, _, adapter, step = setup()
    describe = cfn.describe_change_set

    def view(**kwargs):
        raw = describe(**kwargs)
        if not kwargs.get("IncludePropertyValues"):
            return {**raw, "Changes": []}
        return raw

    cfn.describe_change_set = view
    with pytest.raises(StepError, match="disagree"):
        adapter.prepare(step, now=NOW)


def test_property_value_drift_changes_evidence_and_blocks_execution():
    _, cfn, _, adapter, step = setup()
    resource = cfn.raw["Changes"][0]["ResourceChange"]
    resource["BeforeContext"] = '{"Properties":{"BucketName":"before"}}'
    resource["AfterContext"] = '{"Properties":{"BucketName":"approved"}}'
    preview = adapter.prepare(step, now=NOW)
    resource["AfterContext"] = '{"Properties":{"BucketName":"substituted"}}'
    with pytest.raises(StepError, match="baseline changed"):
        adapter.execute_reviewed(step, preview, CONTEXT, before_mutation=lambda: None)
    assert not any(name == "execute_change_set" for name, _ in cfn.calls)


def test_repeated_pagination_token_fails_closed():
    _, cfn, _, adapter, step = setup()
    cfn.pages = [{**cfn.raw, "NextToken": "0"}]
    with pytest.raises(StepError, match="repeated"):
        adapter.prepare(step, now=NOW)


@pytest.mark.parametrize(
    "change",
    [
        {"Replacement": "Conditional"},
        {"Details": [{"Evaluation": "Dynamic"}]},
        {
            "Details": [{
                "Evaluation": "Dynamic",
                "Target": {
                    "Attribute": "Properties",
                    "Name": "BucketName",
                    "RequiresRecreation": "Never",
                    "BeforeValue": "before",
                    "AfterValue": "after",
                },
            }],
        },
        {"ResourceType": "Custom::MutatesAuthentication"},
        {"Action": "Import"},
    ],
)
def test_unknown_effects_are_explicit_coverage_gaps(change):
    _, cfn, _, adapter, step = setup()
    cfn.raw["Changes"][0]["ResourceChange"].update(change)
    preview = adapter.prepare(step, now=NOW)
    assert preview.coverage_gaps
    with pytest.raises(StepError, match="incomplete coverage"):
        receipt_for(step, preview)


@pytest.mark.parametrize(
    "template",
    [
        {"Resources": {"X": {"Type": "Custom::Something"}}},
        {"Resources": {"X": {"Type": "AWS::CloudFormation::Stack"}}},
        {"Resources": {}, "Transform": "AWS::Serverless-2016-10-31"},
        {
            "Resources": {
                "X": {"Type": "AWS::S3::Bucket", "Properties": {"Name": "{{resolve:ssm:value}}"}}
            }
        },
        {"Resources": {}, "Parameters": {"Password": {"Type": "String", "NoEcho": True}}},
    ],
)
def test_unsupported_templates_fail_locally(template):
    with pytest.raises(ValueError):
        CloudFormationReviewRequest(
            stack_name="example",
            region="us-west-2",
            template_body=json.dumps(template),
            role_arn=ROLE,
        )


def test_removing_old_custom_resources_is_also_unsupported():
    _, cfn, _, adapter, step = setup()
    cfn.body = json.dumps({"Resources": {"X": {"Type": "Custom::MutatesAuthentication"}}})
    with pytest.raises(ValueError, match="custom resources"):
        adapter.prepare(step, now=NOW)
    assert not any(name == "create_change_set" for name, _ in cfn.calls)


def test_request_requires_every_parameter_and_rejects_wrong_plan_inputs():
    with pytest.raises(ValueError, match="every template parameter"):
        CloudFormationReviewRequest(
            stack_name="example",
            region="us-west-2",
            template_body=json.dumps({"Resources": {}, "Parameters": {"Name": {"Type": "String"}}}),
            role_arn=ROLE,
        )
    _, cfn, _, adapter, step = setup()
    changed = replace(step, resource=replace(step.resource, metadata={INPUTS_DIGEST_KEY: "0" * 64}))
    with pytest.raises(StepError, match="exact CloudFormation request"):
        adapter.prepare(changed, now=NOW)
    assert cfn.calls == []


def test_exact_cleanup_does_not_delete_stack_or_discover_by_prefix():
    _, cfn, _, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    adapter.discard(preview)
    assert cfn.calls[-1] == ("delete_change_set", {"StackName": STACK, "ChangeSetName": CHANGE_SET})
    forged = preview.model_copy(
        update={"execution_ref": CHANGE_SET.replace("123456789012", "999999999999")}
    )
    with pytest.raises(StepError, match="outside"):
        adapter.discard(forged)


def test_applied_template_mismatch_is_a_failure_after_provider_success():
    _, cfn, _, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    cfn.apply_wrong_template = True
    with pytest.raises(StepError, match="deployed template"):
        adapter.execute_reviewed(step, preview, CONTEXT, before_mutation=lambda: None)
    assert any(name == "stack_update_complete" for name, _ in cfn.calls)


def test_preparation_wire_inputs_match_the_pinned_botocore_model():
    # Stubber validates actual SDK shape and expected parameters without AWS.
    request, fake, _, _, step = setup()
    client = boto3.client(
        "cloudformation",
        region_name="us-west-2",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    from botocore.stub import ANY

    with Stubber(client) as stub:
        stub.add_response("describe_stacks", {"Stacks": [fake.stack]}, {"StackName": "example"})
        stub.add_response(
            "get_template",
            {"TemplateBody": OLD_TEMPLATE},
            {"StackName": STACK, "TemplateStage": "Original"},
        )
        stub.add_response(
            "create_change_set",
            {"Id": CHANGE_SET, "StackId": STACK},
            {
                "StackName": STACK,
                "ChangeSetName": ANY,
                "ChangeSetType": "UPDATE",
                "ClientToken": ANY,
                "Description": f"aigp-inputs:{request.digest}",
                "TemplateBody": TEMPLATE,
                "RoleARN": ROLE,
                "Parameters": [],
                "Tags": [],
                "Capabilities": [],
                "IncludeNestedStacks": False,
                "DisableValidation": False,
            },
        )
        stub.add_response(
            "describe_change_set", fake.raw, {"StackName": STACK, "ChangeSetName": CHANGE_SET}
        )
        stub.add_response(
            "describe_change_set", fake.raw, {"StackName": STACK, "ChangeSetName": CHANGE_SET}
        )
        stub.add_response(
            "describe_change_set",
            fake.raw,
            {"StackName": STACK, "ChangeSetName": CHANGE_SET, "IncludePropertyValues": True},
        )
        stub.add_response(
            "get_template",
            {"TemplateBody": TEMPLATE},
            {
                "StackName": STACK,
                "ChangeSetName": CHANGE_SET,
                "TemplateStage": "Original",
            },
        )
        stub.add_response("describe_stacks", {"Stacks": [fake.stack]}, {"StackName": "example"})
        stub.add_response(
            "get_template",
            {"TemplateBody": OLD_TEMPLATE},
            {"StackName": STACK, "TemplateStage": "Original"},
        )
        session = Session(fake)
        original = session.client
        session.client = lambda service, region_name: (
            client if service == "cloudformation" else original(service, region_name=region_name)
        )
        adapter = CloudFormationReviewAdapter(request, TARGET, session=session)
        assert adapter.prepare(step, now=NOW).execution_ref == CHANGE_SET
        stub.assert_no_pending_responses()


def test_parameter_values_are_bound_without_persisting_raw_inputs_in_receipt():
    request = CloudFormationReviewRequest(
        stack_name="example",
        region="us-west-2",
        role_arn=ROLE,
        template_body=json.dumps({"Resources": {}, "Parameters": {"Name": {"Type": "String"}}}),
        parameters=(CloudFormationInput(key="Name", value="nonsecret-name"),),
    )
    assert (
        request.digest
        != request.model_copy(
            update={
                "parameters": (CloudFormationInput(key="Name", value="changed-name"),),
            }
        ).digest
    )


def constrained_request(definition, value):
    """A review request whose one parameter has `definition` and `value`."""
    return CloudFormationReviewRequest(
        stack_name="example",
        region="us-west-2",
        role_arn=ROLE,
        template_body=json.dumps({"Resources": {}, "Parameters": {"Input": definition}}),
        parameters=(CloudFormationInput(key="Input", value=value),),
    )


@pytest.mark.parametrize(
    ("definition", "value", "constraint"),
    [
        (
            {
                "Type": "String",
                "AllowedPattern": r"^approved-applications/layers/[a-f0-9]{64}\.zip$",
            },
            "installation/layer.zip",
            "AllowedPattern",
        ),
        (
            {
                "Type": "String",
                "AllowedPattern": r"^$|^approved-platform/onboarding/[a-f0-9]{64}\.json$",
            },
            "installation/config.json",
            "AllowedPattern",
        ),
        ({"Type": "String", "AllowedPattern": "[a-z]+"}, "prefix/value", "AllowedPattern"),
        ({"Type": "String", "AllowedPattern": r"\d+"}, "١٢٣", "AllowedPattern"),
        ({"Type": "String", "MinLength": 3}, "ab", "MinLength"),
        ({"Type": "String", "MaxLength": 2}, "abc", "MaxLength"),
        ({"Type": "String", "AllowedValues": ["false", "true"]}, "TRUE", "AllowedValues"),
        ({"Type": "Number", "MinValue": 1}, "0.5", "MinValue"),
        ({"Type": "Number", "MaxValue": 10}, "10.01", "MaxValue"),
        ({"Type": "Number", "AllowedValues": [1, 2]}, "3", "AllowedValues"),
        ({"Type": "Number"}, "NaN", "finite Number"),
        ({"Type": "Number"}, "Infinity", "finite Number"),
        ({"Type": "List<Number>"}, "1,not-a-number", "finite Number"),
        ({"Type": "CommaDelimitedList", "AllowedValues": ["dev", "prod"]}, "dev,other", "AllowedValues"),
        ({"Type": "CommaDelimitedList", "AllowedPattern": "[a-z]+"}, "dev,prod2", "AllowedPattern"),
        ({"Type": "String", "AllowedPattern": "["}, "value", "unsupported AllowedPattern"),
        ({"Type": "String", "AllowedValues": []}, "value", "invalid AllowedValues"),
    ],
)
def test_parameter_preflight_rejects_invalid_reviewed_values(definition, value, constraint):
    with pytest.raises(ValueError, match=constraint) as rejected:
        constrained_request(definition, value)
    assert value not in str(rejected.value).split("\n", 1)[0]


@pytest.mark.parametrize(
    ("definition", "value"),
    [
        (
            {"Type": "String", "AllowedPattern": r"^approved-applications/layers/[a-f0-9]{64}\.zip$"},
            f"approved-applications/layers/{'a' * 64}.zip",
        ),
        ({"Type": "String", "AllowedPattern": r"^$|^approved-platform/onboarding/[a-f0-9]{64}\.json$"}, ""),
        ({"Type": "String", "MinLength": 3, "MaxLength": 3}, "abc"),
        ({"Type": "Number", "MinValue": 1, "MaxValue": 2, "AllowedValues": [1, 2]}, "1.0"),
        ({"Type": "CommaDelimitedList", "AllowedPattern": "[a-z]+", "AllowedValues": ["dev", "prod"]}, "dev, prod"),
        ({"Type": "List<Number>"}, "1, 2.5"),
    ],
)
def test_parameter_preflight_accepts_constraints_at_their_boundaries(definition, value):
    assert constrained_request(definition, value).parameters[0].value == value


def test_unvalidated_request_copy_cannot_open_provider_ports():
    request = constrained_request({"Type": "String", "AllowedPattern": "[a-z]+"}, "valid")
    copied = request.model_copy(
        update={"parameters": (CloudFormationInput(key="Input", value="bad/key"),)}
    )
    cfn = CloudFormation(copied)
    session = Session(cfn)
    _, _, _, _, step = setup()
    adapter = CloudFormationReviewAdapter(copied, TARGET, session=session)
    with pytest.raises(ValueError, match="AllowedPattern"):
        adapter.prepare(step, now=NOW)
    assert session.services == [] and cfn.calls == []


def test_preparation_is_recorded_before_any_create_and_supports_exact_recovery():
    request, cfn, session, _, step = setup()
    recorded = []

    def record(baseline, name):
        assert not any(operation == "create_change_set" for operation, _ in cfn.calls)
        recorded.append((baseline, name))

    adapter = CloudFormationReviewAdapter(
        request,
        TARGET,
        session=session,
        record_preparation=record,
    )
    preview = adapter.prepare(step, now=NOW)
    baseline, name = recorded[0]
    assert baseline == preview.baseline
    assert (
        next(kwargs for operation, kwargs in cfn.calls if operation == "create_change_set")[
            "ChangeSetName"
        ]
        == name
    )
    adapter.discard_recorded(baseline, name)
    assert cfn.calls[-1] == ("delete_change_set", {"StackName": STACK, "ChangeSetName": CHANGE_SET})


def test_preparation_journal_fault_prevents_provider_write():
    request, cfn, session, _, step = setup()

    def broken_journal(_baseline, _name):
        raise RuntimeError("journal unavailable")

    adapter = CloudFormationReviewAdapter(
        request,
        TARGET,
        session=session,
        record_preparation=broken_journal,
    )
    with pytest.raises(RuntimeError, match="journal unavailable"):
        adapter.prepare(step, now=NOW)
    assert not any(operation == "create_change_set" for operation, _ in cfn.calls)


@pytest.mark.parametrize("status", ["EXECUTE_COMPLETE", "EXECUTE_FAILED"])
@pytest.mark.parametrize("recorded", [False, True])
def test_executed_change_sets_are_retained_as_provider_history(status, recorded):
    _, cfn, _, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    cfn.raw["ExecutionStatus"] = status
    if recorded:
        result = adapter.discard_recorded(preview.baseline, cfn.raw["ChangeSetName"])
    else:
        result = adapter.discard(preview)
    assert result is False
    assert not any(operation == "delete_change_set" for operation, _ in cfn.calls)


@pytest.mark.parametrize("status", ["EXECUTE_IN_PROGRESS", "UNRECOGNIZED"])
@pytest.mark.parametrize("recorded", [False, True])
def test_cleanup_rejects_executing_or_unknown_change_set_states(status, recorded):
    _, cfn, _, adapter, step = setup()
    preview = adapter.prepare(step, now=NOW)
    cfn.raw["ExecutionStatus"] = status
    with pytest.raises(StepError, match="executing or unknown"):
        if recorded:
            adapter.discard_recorded(preview.baseline, cfn.raw["ChangeSetName"])
        else:
            adapter.discard(preview)
    assert not any(operation == "delete_change_set" for operation, _ in cfn.calls)
