"""Tests for provider-neutral deployment-contract derivation."""

from dataclasses import FrozenInstanceError

import pytest

from agentic_harness_testing.deployment_contracts.models import (
    IAMActionSet,
    InfrastructureReferenceGraph,
    OperationInventory,
    OperationRequirement,
    ReferenceConsumer,
    ReferenceProducer,
)
from agentic_harness_testing.deployment_contracts.validation import (
    action_is_covered,
    validate_iam_coverage,
    validate_reference_graph,
)


def _inventory(*requirements: OperationRequirement) -> OperationInventory:
    return OperationInventory(requirements=requirements)


def test_operation_inventory_derives_exact_actions_and_is_immutable() -> None:
    inventory = _inventory(
        OperationRequirement(
            owner="gateway",
            provider="aws",
            service="bedrock-agentcore",
            operation="invoke_gateway",
            iam_actions=("bedrock-agentcore:InvokeGateway",),
        ),
        OperationRequirement(
            owner="registry",
            provider="aws",
            service="bedrock-agentcore",
            operation="read_target",
            iam_actions=(
                "bedrock-agentcore:GetGatewayTarget",
                "bedrock-agentcore:InvokeGateway",
            ),
        ),
    )

    assert inventory.required_actions == (
        "bedrock-agentcore:GetGatewayTarget",
        "bedrock-agentcore:InvokeGateway",
    )
    with pytest.raises(FrozenInstanceError):
        inventory.requirements = ()  # type: ignore[misc]


def test_operation_contracts_reject_invalid_or_ambiguous_inventory() -> None:
    with pytest.raises(ValueError, match="must be concrete"):
        OperationRequirement(
            owner="gateway",
            provider="aws",
            service="agentcore",
            operation="invoke",
            iam_actions=("bedrock-agentcore:Invoke*",),
        )

    requirement = OperationRequirement(
        owner="gateway",
        provider="aws",
        service="agentcore",
        operation="invoke",
        iam_actions=("bedrock-agentcore:InvokeGateway",),
    )
    with pytest.raises(ValueError, match="duplicate requirements"):
        _inventory(requirement, requirement)


def test_iam_coverage_accepts_exact_wildcard_and_case_insensitive_matches() -> None:
    inventory = _inventory(
        OperationRequirement(
            owner="gateway",
            provider="aws",
            service="agentcore",
            operation="invoke",
            iam_actions=(
                "bedrock-agentcore:GetGatewayTarget",
                "bedrock-agentcore:InvokeGateway",
            ),
        ),
        OperationRequirement(
            owner="audit",
            provider="aws",
            service="dynamodb",
            operation="write_audit",
            iam_actions=("dynamodb:PutItem",),
        ),
    )

    report = validate_iam_coverage(
        inventory,
        IAMActionSet(
            actions=(
                "BEDROCK-AGENTCORE:Invoke*",
                "bedrock-agentcore:GetGatewayTarget",
                "dynamodb:PutItem",
            )
        ),
    )

    assert report.passed
    assert report.missing_actions == ()
    assert action_is_covered("dynamodb:PutItem", "*")

    global_wildcard = validate_iam_coverage(inventory, IAMActionSet(actions=("*",)))
    assert global_wildcard.passed


def test_iam_coverage_reports_every_missing_action_deterministically() -> None:
    inventory = _inventory(
        OperationRequirement(
            owner="gateway",
            provider="aws",
            service="agentcore",
            operation="invoke",
            iam_actions=(
                "bedrock-agentcore:GetGatewayTarget",
                "bedrock-agentcore:InvokeGateway",
            ),
        )
    )

    first = validate_iam_coverage(
        inventory,
        IAMActionSet(actions=("bedrock-agentcore:GetGateway",)),
    )
    second = validate_iam_coverage(
        _inventory(*reversed(inventory.requirements)),
        IAMActionSet(actions=("bedrock-agentcore:GetGateway",)),
    )

    assert not first.passed
    assert first.missing_actions == (
        "bedrock-agentcore:GetGatewayTarget",
        "bedrock-agentcore:InvokeGateway",
    )
    assert {issue.code for issue in first.issues} == {"iam.action_not_covered"}
    assert first.digest == second.digest


def test_empty_iam_action_set_reports_all_derived_requirements() -> None:
    inventory = _inventory(
        OperationRequirement(
            owner="audit",
            provider="aws",
            service="dynamodb",
            operation="write",
            iam_actions=("dynamodb:PutItem",),
        )
    )

    report = validate_iam_coverage(inventory, IAMActionSet(actions=()))

    assert report.missing_actions == ("dynamodb:PutItem",)
    assert not report.passed


def test_reference_graph_accepts_known_consumers_and_stable_dependency_order() -> None:
    graph = InfrastructureReferenceGraph(
        producers=(
            ReferenceProducer(
                owner="gateway",
                key="gateway.endpoint",
                dependencies=("network.vpc_id",),
            ),
            ReferenceProducer(owner="network", key="network.vpc_id"),
            ReferenceProducer(
                owner="runtime",
                key="runtime.arn",
                dependencies=("gateway.endpoint",),
            ),
        ),
        consumers=(
            ReferenceConsumer(owner="consumer", key="runtime.arn"),
            ReferenceConsumer(owner="optional-demo", key="demo.endpoint", required=False),
        ),
    )

    report = validate_reference_graph(graph)

    assert report.passed
    assert report.producer_order == (
        "network.vpc_id",
        "gateway.endpoint",
        "runtime.arn",
    )


def test_reference_graph_rejects_duplicate_and_unknown_required_references() -> None:
    graph = InfrastructureReferenceGraph(
        producers=(
            ReferenceProducer(owner="gateway-a", key="gateway.endpoint"),
            ReferenceProducer(owner="gateway-b", key="gateway.endpoint"),
        ),
        consumers=(ReferenceConsumer(owner="consumer", key="runtime.arn"),),
    )

    report = validate_reference_graph(graph)

    assert not report.passed
    assert [issue.code for issue in report.issues] == [
        "reference.duplicate_producer",
        "reference.unknown_required_consumer",
    ]


@pytest.mark.parametrize(
    "key",
    (
        "database.password",
        "identity.api_key",
        "runtime.access-key",
        "gateway.clientsecret",
        "tools.credentials",
    ),
)
def test_reference_graph_rejects_secret_like_keys(key: str) -> None:
    report = validate_reference_graph(
        InfrastructureReferenceGraph(
            producers=(ReferenceProducer(owner="unsafe", key=key),),
        )
    )

    assert [issue.code for issue in report.issues] == ["reference.secret_like_key"]


def test_reference_graph_reports_unknown_dependencies_and_cycles() -> None:
    graph = InfrastructureReferenceGraph(
        producers=(
            ReferenceProducer(
                owner="gateway",
                key="gateway.endpoint",
                dependencies=("runtime.arn", "network.vpc_id"),
            ),
            ReferenceProducer(
                owner="runtime",
                key="runtime.arn",
                dependencies=("gateway.endpoint",),
            ),
        )
    )

    report = validate_reference_graph(graph)

    assert not report.passed
    assert {issue.code for issue in report.issues} == {
        "reference.producer_dependency_cycle",
        "reference.unknown_producer_dependency",
    }
    assert report.producer_order == ()


def test_reference_graph_reports_direct_self_cycle() -> None:
    report = validate_reference_graph(
        InfrastructureReferenceGraph(
            producers=(
                ReferenceProducer(
                    owner="gateway",
                    key="gateway.endpoint",
                    dependencies=("gateway.endpoint",),
                ),
            )
        )
    )

    assert [issue.code for issue in report.issues] == ["reference.producer_dependency_cycle"]


def test_reference_graph_and_report_digests_ignore_declaration_order() -> None:
    producers = (
        ReferenceProducer(owner="network", key="network.vpc_id"),
        ReferenceProducer(
            owner="gateway",
            key="gateway.endpoint",
            dependencies=("network.vpc_id",),
        ),
    )
    consumers = (
        ReferenceConsumer(owner="runtime", key="gateway.endpoint"),
        ReferenceConsumer(owner="consumer", key="network.vpc_id"),
    )

    first_graph = InfrastructureReferenceGraph(producers=producers, consumers=consumers)
    second_graph = InfrastructureReferenceGraph(
        producers=tuple(reversed(producers)),
        consumers=tuple(reversed(consumers)),
    )
    first_report = validate_reference_graph(first_graph)
    second_report = validate_reference_graph(second_graph)

    assert first_graph.digest == second_graph.digest
    assert first_report.digest == second_report.digest
