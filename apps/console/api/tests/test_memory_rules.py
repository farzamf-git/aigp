"""Local and isolated rungs for the hub memory rules (plan WP CTL-8, gap 33).

Hermetic: kit templates as data and a fake AgentCore Memory control client. No network.
"""

import pytest
from pydantic import ValidationError

from agentic_harness.core.control_bundle import MemoryRules, MemoryStrategyRule, MemoryStrategyType
from agentic_harness.execution.memory import NamespaceKeySpec
from agentic_harness.execution.memory.providers.agentcore.client import AgentCoreMemoryControl
from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.build_review import RuleStatus
from aigp_console_api.onboarding import hookup_flow as flow

KEY = "arn:aws:kms:us-west-2:111122223333:key/44444444-4444-4444-4444-444444444444"
RULES = MemoryRules(
    namespace_keys=(NamespaceKeySpec(key="tenant", allowed_values=("a", "b")),),
    event_expiry_days=30,
    encryption_key_arn=KEY,
    iam_condition_keys=("bedrock-agentcore:namespace",),
    record_expiry_days=90,
    strategies=(
        MemoryStrategyRule(name="facts", type=MemoryStrategyType.SEMANTIC, record_expiry_days=60),
    ),
)


def strategy(kind="SemanticMemoryStrategy", name="facts", days=60):
    body = {"Name": name, "Namespaces": ["/facts/{actorId}"]}
    if days is not None:
        body["RecordExpirySpecification"] = {"RecordExpiryDurationDays": days}
    return {kind: body}


def memory(**changes):
    properties = {
        "Name": "probe",
        "EventExpiryDuration": 30,
        "EncryptionKeyArn": {"Ref": "MemoryKey"},
        "MemoryStrategies": [strategy()],
        "NamespaceKeys": [{"Key": "tenant", "Validation": {"AllowedValues": ["b", "a"]}}],
        **changes,
    }
    return {
        "Resources": {"Memory": {"Type": "AWS::BedrockAgentCore::Memory", "Properties": properties}}
    }


def check(template, rules=RULES):
    return {item.rule_id: item for item in flow.memory_results(template, rules, {"MemoryKey": KEY})}


def test_a_kit_that_meets_the_hub_and_adds_a_strategy_passes():
    template = memory(MemoryStrategies=[strategy(), strategy("SummaryMemoryStrategy", "notes", 31)])
    assert check(template)["hub:memory:Memory"].status is RuleStatus.MET


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"MemoryStrategies": []}, "removes or changes the SEMANTIC strategy facts"),
        ({"MemoryStrategies": [strategy("SummaryMemoryStrategy")]}, "removes or changes"),
        ({"MemoryStrategies": [strategy(days=61)]}, "keeps records longer than 60 days"),
        ({"MemoryStrategies": [strategy(days=None)]}, "keeps records longer than 60 days"),
        (
            {"MemoryStrategies": [strategy(), strategy("SummaryMemoryStrategy", "notes", None)]},
            "strategy notes keeps records longer than 90 days",
        ),
        (
            {
                "MemoryStrategies": [
                    strategy(),
                    *(strategy("SummaryMemoryStrategy", f"s{i}", 31) for i in range(6)),
                ]
            },
            "over the hub's limit of 6",
        ),
        ({"EventExpiryDuration": 31}, "over the hub's 30"),
        ({"EncryptionKeyArn": "arn:aws:kms:us-west-2:111122223333:key/other"}, "hub's memory key"),
        ({"NamespaceKeys": [{"Key": "tenant"}]}, "namespace key tenant"),
    ],
)
def test_a_kit_with_a_weaker_memory_is_refused(changes, reason):
    result = check(memory(**changes))["hub:memory:Memory"]
    assert result.status is RuleStatus.MISSING and result.blocking
    assert reason in result.reason


def test_a_value_aigp_cannot_read_is_unknown_and_blocks():
    result = check(memory(EventExpiryDuration={"Fn::FindInMap": ["M", "x", "y"]}))[
        "hub:memory:Memory"
    ]
    assert result.status is RuleStatus.UNKNOWN and result.blocking


def test_memory_access_without_the_hub_iam_conditions_is_refused():
    def role(statement):
        return {
            "Type": "AWS::IAM::Role",
            "Properties": {"Policies": [{"PolicyDocument": {"Statement": [statement]}}]},
        }

    template = memory()
    template["Resources"] |= {
        "Bare": role(
            {"Sid": "Mem", "Effect": "Allow", "Action": "bedrock-agentcore:*Event", "Resource": "*"}
        ),
        "Scoped": role(
            {
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:RetrieveMemoryRecords"],
                "Resource": "*",
                "Condition": {"StringLike": {"bedrock-agentcore:Namespace": "/facts/*"}},
            }
        ),
        "Other": role({"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}),
    }
    results = check(template)
    assert results["hub:memory:iam:Bare"].status is RuleStatus.MISSING
    assert "Mem" in results["hub:memory:iam:Bare"].reason
    assert "hub:memory:iam:Scoped" not in results and "hub:memory:iam:Other" not in results


def test_the_hub_memory_rules_are_part_of_preflight():
    from apps.console.api.tests.test_hookup_flow import (
        DATA_KEY,
        TEMPLATE,
        bundle,
        failed,
        run_preflight,
    )

    template = {
        **TEMPLATE,
        "Resources": {**TEMPLATE["Resources"], **memory(EventExpiryDuration=8)["Resources"]},
    }
    report = run_preflight(
        template=template,
        parameters={"DataKey": DATA_KEY, "MemoryKey": KEY},
        the_bundle=bundle(memory_rules=MemoryRules()),
    )
    assert "hub:memory:Memory" in failed(report)


@pytest.mark.parametrize(
    "changes",
    [
        {
            "strategies": tuple(
                MemoryStrategyRule(name=f"s{i}", type=MemoryStrategyType.SEMANTIC) for i in range(7)
            )
        },
        {"record_expiry_days": 30},
        {"record_expiry_days": 31},  # the Controller strategy keeps records 60 days
        {"encryption_key_arn": "arn:aws:kms:us-west-2:111122223333:alias/memory"},
        {"iam_condition_keys": ("namespace",)},
        {"event_expiry_days": 366},
    ],
)
def test_hub_memory_rules_outside_the_agentcore_limits_are_refused(changes):
    with pytest.raises(ValidationError):
        MemoryRules(**(RULES.model_dump() | changes))


# --- isolated rung: read-back from a fake memory provider -----------------------------------------


@shaped("bedrock-agentcore-control")
class FakeControlClient:
    def __init__(self, memory):
        self.memory = memory

    def get_memory(self, **request):
        assert request == {"memoryId": "memory-0001a"}
        return {"memory": self.memory}


def readback(**changes):
    deployed = {
        "id": "memory-0001a",
        "eventExpiryDuration": 30,
        "encryptionKeyArn": KEY,
        "strategies": [
            {
                "name": "facts",
                "type": "SEMANTIC",
                "recordExpirySpecification": {"recordExpiryDurationDays": 60},
            }
        ],
        "namespaceKeys": [{"key": "tenant", "validation": {"allowedValues": ["a", "b"]}}],
        **changes,
    }
    response = AgentCoreMemoryControl(client=FakeControlClient(deployed)).get_memory("memory-0001a")
    return flow.memory_readback_result(response, RULES)


def test_the_deployed_memory_matches_the_hub_rules_on_read_back():
    assert readback().status is RuleStatus.MET
    assert readback(eventExpiryDuration=90).status is RuleStatus.MISSING
    assert readback(strategies=[{"name": "facts", "type": "SEMANTIC"}]).status is RuleStatus.UNKNOWN
    assert flow.memory_readback_result(None, RULES).status is RuleStatus.MISSING
