"""Actual DeploymentEngine checkpoints with exact read-only capacity fixtures."""

from types import SimpleNamespace

import pytest

from agentic_harness_delivery.deployment import (
    DeploymentEngine,
    DeploymentPlan,
    LifecycleAction,
    PlanStep,
    ResourceKind,
    ResourceRef,
    StepError,
)
from agentic_harness_delivery.deployment.integrations import AuthorizationContext
from agentic_harness_delivery.deployment.integrations.runtime_capacity import (
    AgentCoreRuntimeCapacityPreflight,
)
from agentic_harness_testing.aws_shapes import shaped

PROVIDER_ID = "example-1234567890"
ARN = f"arn:aws:bedrock-agentcore:us-east-1:123456789012:capacity-provider/{PROVIDER_ID}"
CONTEXT = AuthorizationContext(
    principal_ref="operator",
    principal_arn="arn:aws:iam::123456789012:role/operator",
    account_id="123456789012",
    environment="test",
    change_ref="change",
    trace_id="trace",
    workload_ref="application",
    authentication_request_id="authenticated",
)


def resource(**metadata):
    """An AgentCore Runtime resource on the test capacity provider, with `metadata` overrides."""
    return ResourceRef(
        "runtime",
        ResourceKind.AGENTCORE_RUNTIME,
        "example",
        "us-east-1",
        metadata={
            "compute_type": "INSTANCES",
            "capacity_provider_id": PROVIDER_ID,
            "capacity_provider_arn": ARN,
            "idle_runtime_session_timeout_seconds": 900,
            "max_lifetime_seconds": 28_800,
            **metadata,
        },
    )


def plan(ref=None, *, action=LifecycleAction.DEPLOY):
    """A one-step deployment plan for the Runtime resource."""
    return DeploymentPlan(
        "deploy", "application", (PlanStep("runtime", action, ref or resource()),)
    )


@shaped("bedrock-agentcore-control")
class Capacity:
    """Shape-checked fake AgentCore control client that answers GetCapacityProvider."""

    meta = SimpleNamespace(region_name="us-east-1")

    def __init__(self, *, maximum=28_800, **overrides):
        self.calls = []
        self.response = {
            "capacityProviderId": PROVIDER_ID,
            "capacityProviderArn": ARN,
            "status": "READY",
            "computeConfiguration": {
                "ec2Configuration": {"lifecycleConfiguration": {"maxLifetime": maximum}}
            },
            "ResponseMetadata": {"RequestId": "capacity-read"},
            **overrides,
        }

    def get_capacity_provider(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class Executor:
    """Deployment executor that records each write."""

    def __init__(self):
        self.writes = []

    def execute(self, step, context):
        """Record the step as written."""
        self.writes.append(step.step_id)
        return ("created",)

    def execute_prepared(self, step, context, *, before_mutation):
        """Run the pre-mutation check, then execute the step."""
        before_mutation()
        return self.execute(step, context)


def composed(capacity, evidence):
    """The capacity preflight wired to the fake client and an evidence list."""
    return AgentCoreRuntimeCapacityPreflight(
        {"us-east-1": capacity}, evidence_sink=evidence.append, provider_invoked=False
    )


def test_actual_deployment_checks_selected_provider_and_records_controlled_read_evidence():
    capacity, evidence, executor = Capacity(), [], Executor()
    result = DeploymentEngine(executor, preflight=composed(capacity, evidence)).execute(
        plan(), CONTEXT
    )
    assert result.status == "succeeded"
    assert executor.writes == ["runtime"]
    assert capacity.calls == [{"capacityProviderId": PROVIDER_ID}] * 2
    assert evidence[0].capacity_provider_arn == ARN
    assert evidence[0].capacity_max_lifetime_seconds == 28_800
    assert evidence[0].provider_request_id == "capacity-read"
    assert evidence[0].provider_invoked is False


def test_capacity_changed_during_executor_reads_blocks_actual_write():
    capacity = Capacity()

    class ReadThenWrite(Executor):
        def execute_prepared(self, step, context, *, before_mutation):
            capacity.response["computeConfiguration"]["ec2Configuration"]["lifecycleConfiguration"][
                "maxLifetime"
            ] = 27_000
            before_mutation()
            return self.execute(step, context)

    executor = ReadThenWrite()
    with pytest.raises(StepError, match="lifetime"):
        DeploymentEngine(executor, preflight=composed(capacity, [])).execute(plan(), CONTEXT)
    assert executor.writes == []
    assert len(capacity.calls) == 2


def test_instances_executor_requires_actual_mutation_checkpoint():
    class UncheckedExecutor:
        def execute(self, step, context):
            raise AssertionError("must not execute")

    with pytest.raises(StepError, match="mutation checkpoints"):
        DeploymentEngine(UncheckedExecutor(), preflight=composed(Capacity(), [])).execute(
            plan(), CONTEXT
        )


def test_missing_capacity_preflight_blocks_executor_and_microvm_is_compatible():
    executor = Executor()
    with pytest.raises(StepError, match="preflight"):
        DeploymentEngine(executor).execute(plan(), CONTEXT)
    assert executor.writes == []
    microvm = ResourceRef("runtime", ResourceKind.AGENTCORE_RUNTIME, "example", "us-east-1")
    assert DeploymentEngine(executor).execute(plan(microvm), CONTEXT).status == "succeeded"


@pytest.mark.parametrize("maximum", [28_799, None, True, 1_209_601])
def test_provider_lifetime_bound_fails_before_any_write(maximum):
    executor, evidence = Executor(), []
    with pytest.raises(StepError, match="lifetime"):
        DeploymentEngine(executor, preflight=composed(Capacity(maximum=maximum), evidence)).execute(
            plan(), CONTEXT
        )
    assert executor.writes == []
    assert evidence == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"capacityProviderId": "different-1234567890"},
        {"capacityProviderArn": ARN.replace("us-east-1", "us-west-2")},
        {"capacityProviderArn": ARN.replace("123456789012", "999999999999")},
        {"capacityProviderArn": ARN + "other"},
        {"status": "UPDATING"},
    ],
)
def test_wrong_provider_scope_and_unready_status_fail_closed(overrides):
    executor = Executor()
    with pytest.raises(StepError, match="scope"):
        DeploymentEngine(executor, preflight=composed(Capacity(**overrides), [])).execute(
            plan(), CONTEXT
        )
    assert executor.writes == []


def test_missing_or_wrong_region_client_fails_without_provider_read():
    capacity, executor = Capacity(), Executor()
    capacity.meta = SimpleNamespace(region_name="us-west-2")
    with pytest.raises(StepError, match="Region"):
        DeploymentEngine(executor, preflight=composed(capacity, [])).execute(plan(), CONTEXT)
    assert capacity.calls == []
    assert executor.writes == []


def test_readonly_retained_step_never_reads_capacity():
    capacity = Capacity()
    preflight = composed(capacity, [])
    preflight.check(plan(action=LifecycleAction.RETAIN).steps[0], CONTEXT)
    assert capacity.calls == []


@pytest.mark.parametrize(
    "changes",
    [
        {"max_lifetime_seconds": None},
        {"idle_runtime_session_timeout_seconds": None},
        {"max_lifetime_seconds": True},
        {"max_lifetime_seconds": 1_209_601},
        {"idle_runtime_session_timeout_seconds": 28_801},
    ],
)
def test_instances_requires_explicit_validated_lifecycle_fields(changes):
    with pytest.raises(ValueError, match="lifecycle"):
        resource(**changes)


def test_before_mutation_checkpoint_repeats_generic_preflight_after_adapter_reads():
    """Use the existing reviewed executor checkpoint, without a cloud write."""
    from tests.unit.agentic_deployment.test_deployment_review import Ports, objects

    intent, receipt = objects()
    from agentic_harness_delivery.deployment.planning.review import bind_review_receipt
    from tests.unit.agentic_deployment.test_deployment_review import CONTEXT as REVIEW_CONTEXT
    from tests.unit.agentic_deployment.test_deployment_review import NOW

    reviewed = bind_review_receipt(intent, receipt, now=NOW)
    ports = Ports(reviewed, receipt)

    class Guard:
        check_ids = frozenset()

        def __init__(self):
            self.checks = 0

        def check(self, step, context):
            self.checks += 1
            if self.checks == 2:
                raise StepError("changed before write", "refresh")

    guard = Guard()
    with pytest.raises(StepError, match="changed before write"):
        ports.engine(preflight=guard).execute(reviewed, REVIEW_CONTEXT)
    assert guard.checks == 2
    assert ports.executed == []
