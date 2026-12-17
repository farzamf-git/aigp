"""Ownership, capability, SDK-shape, and adapter tests for the Guardrails capability."""

from __future__ import annotations

import botocore.session
import pytest
from botocore.stub import Stubber

from agentic_harness.governance.guardrails import (
    AccountEnforcementBinding,
    AgentCorePolicyGuardrailCheck,
    AgentCoreSafeguard,
    BedrockGuardrailPlan,
    BedrockSafeguard,
    EnforcementScope,
    GuardContentQualifier,
    GuardrailTier,
    apply_guardrail,
    converge_account_enforcement,
    delete_account_enforcement,
    guard_content,
    invoke_guardrail_checks,
)
from agentic_harness.governance.guardrails.integrations import agentcore as agentcore_integration
from agentic_harness_testing.aws_shapes import shaped


def test_guard_content_builds_contextual_grounding_blocks() -> None:
    assert guard_content(
        "verified source",
        qualifiers=(GuardContentQualifier.GROUNDING_SOURCE,),
    ) == {
        "guardContent": {
            "text": {
                "text": "verified source",
                "qualifiers": ["grounding_source"],
            }
        }
    }


def test_managed_plan_rejects_automated_reasoning_with_account_enforcement() -> None:
    plan = BedrockGuardrailPlan(
        guardrail_id="gr-1",
        version="1",
        safeguards=frozenset({BedrockSafeguard.AUTOMATED_REASONING}),
        enforcement_scope=EnforcementScope.ACCOUNT,
        cross_region_profile="us.guardrail.v1:0",
        automated_reasoning_policy_arns=(
            "arn:aws:bedrock:us-west-2:123456789012:automated-reasoning-policy/abc123def456:1",
        ),
    )
    with pytest.raises(ValueError, match="unsupported"):
        plan.validate()


def test_managed_plan_requires_qualified_content_for_grounding() -> None:
    plan = BedrockGuardrailPlan(
        guardrail_id="gr-1",
        version="1",
        safeguards=frozenset({BedrockSafeguard.CONTEXTUAL_GROUNDING}),
    )
    with pytest.raises(ValueError, match="guardContent"):
        plan.validate()


def test_managed_plan_requires_cross_region_profile_for_standard_tier() -> None:
    plan = BedrockGuardrailPlan(
        guardrail_id="gr-1",
        version="1",
        safeguards=frozenset({BedrockSafeguard.CONTENT}),
        content_filter_tier=GuardrailTier.STANDARD,
    )
    with pytest.raises(ValueError, match="cross-region profile"):
        plan.validate()


def test_managed_plan_accepts_current_standard_tier_with_profile() -> None:
    BedrockGuardrailPlan(
        guardrail_id="gr-1",
        version="1",
        safeguards=frozenset({BedrockSafeguard.CONTENT}),
        content_filter_tier=GuardrailTier.STANDARD,
        denied_topics_tier=GuardrailTier.STANDARD,
        cross_region_profile="us.guardrail.v1:0",
    ).validate()


def test_agentcore_policy_descriptor_is_guardrail_semantics_not_cedar() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=("PROMPT_INJECTION",),
        context_paths=("context.input.message",),
        threshold=0.8,
    )
    check.validate(region="us-west-2")
    assert check.required_iam_actions() == ("bedrock:InvokeGuardrailChecks",)


def test_agentcore_policy_descriptor_rejects_wrong_safeguard_category() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.CONTENT_FILTER,
        categories=("PROMPT_INJECTION",),
        context_paths=("context.input.message",),
        threshold=0.8,
    )
    with pytest.raises(ValueError, match="ContentFilter"):
        check.validate(region="us-west-2")


def test_agentcore_policy_descriptor_renders_current_dogwood_function_shapes() -> None:
    prompt_attack = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=("PROMPT_INJECTION",),
        context_paths=("context.input.messages[*].content",),
        threshold=0.8,
    )
    sensitive = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.SENSITIVE_INFORMATION,
        categories=("EMAIL", "PHONE"),
        context_paths=("context.output.choices[*].message.content",),
        threshold=0,
    )

    assert prompt_attack.as_dogwood_checks(region="us-west-2") == (
        'BedrockGuardrails::PromptAttack(["PROMPT_INJECTION"], '
        "[context.input.messages[*].content])"
        '["PROMPT_INJECTION"].confidenceScore'
        '.greaterThanOrEqual(decimal("0.8"))',
    )
    assert sensitive.as_dogwood_checks(region="us-west-2") == (
        'BedrockGuardrails::SensitiveInformation(["EMAIL", "PHONE"], '
        "[context.output.choices[*].message.content])"
        ".maxConfidenceScore()"
        '.greaterThanOrEqual(decimal("0"))',
    )


@pytest.mark.parametrize("region", ("sa-east-1", "us-gov-west-1"))
def test_agentcore_policy_descriptor_rejects_regions_without_current_ga_support(
    region: str,
) -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.CONTENT_FILTER,
        categories=("VIOLENCE",),
        context_paths=("context.input.prompt",),
        threshold=0.5,
    )
    with pytest.raises(ValueError, match="not supported"):
        check.validate(region=region)


def test_agentcore_policy_descriptor_rejects_injected_context_path() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.CONTENT_FILTER,
        categories=("VIOLENCE",),
        context_paths=("context.input.prompt); forbid(principal, action, resource",),
        threshold=0.5,
    )
    with pytest.raises(ValueError, match="safe context"):
        check.validate(region="us-west-2")


def test_agentcore_policy_descriptor_rejects_optional_chaining_not_in_dogwood() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=("PROMPT_INJECTION",),
        context_paths=("context.input?.messages[*].content",),
        threshold=0.8,
    )
    with pytest.raises(ValueError, match="optional chaining"):
        check.validate(region="us-west-2")


def test_agentcore_policy_descriptor_accepts_any_threshold_in_documented_range() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=("PROMPT_INJECTION",),
        context_paths=("context.input.prompt",),
        threshold=0.85,
    )
    check.validate(region="us-west-2")


@pytest.mark.parametrize(
    "category",
    ("JAILBREAK", "PROMPT_INJECTION", "PROMPT_LEAKAGE"),
)
def test_agentcore_policy_descriptor_accepts_current_prompt_attack_categories(
    category: str,
) -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=(category,),
        context_paths=("context.input.prompt",),
        threshold=0.8,
    )
    check.validate(region="us-west-2")


def test_agentcore_policy_descriptor_rejects_unknown_prompt_attack_type() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
        categories=("UNKNOWN_ATTACK",),
        context_paths=("context.input.prompt",),
        threshold=0.8,
    )
    with pytest.raises(ValueError, match="PromptAttack"):
        check.validate(region="us-west-2")


def test_agentcore_policy_descriptor_rejects_unknown_sensitive_entity() -> None:
    check = AgentCorePolicyGuardrailCheck(
        safeguard=AgentCoreSafeguard.SENSITIVE_INFORMATION,
        categories=("BANK_ACCOUNT_NUMBER",),
        context_paths=("context.input.prompt",),
        threshold=0.8,
    )
    with pytest.raises(ValueError, match="SensitiveInformation"):
        check.validate(region="us-west-2")


def test_invoke_guardrail_checks_rejects_unknown_sensitive_entity() -> None:
    with pytest.raises(ValueError, match="SensitiveInformation"):
        invoke_guardrail_checks(
            region="us-west-2",
            messages=[{"role": "user", "content": [{"text": "hello"}]}],
            sensitive_information_entities=("BANK_ACCOUNT_NUMBER",),
            client_factory=lambda _region: object(),
        )


def test_sensitive_information_entities_match_installed_sdk_model() -> None:
    service_model = botocore.session.get_session().get_service_model("bedrock-runtime")
    sdk_entities = set(
        service_model.shape_for("GuardrailChecksSensitiveInformationEntityType").enum
    )
    assert agentcore_integration._SENSITIVE_INFORMATION_ENTITIES == sdk_entities


def test_apply_guardrail_uses_current_sdk_shape() -> None:
    seen = {}

    @shaped("bedrock-runtime")
    class _Client:
        def apply_guardrail(self, **kwargs):
            seen.update(kwargs)
            return {"action": "NONE", "assessments": []}

    apply_guardrail(
        "gr-1",
        "2",
        region="us-west-2",
        content="content",
        source="INPUT",
        output_scope="FULL",
        client_factory=lambda _region: _Client(),
    )
    assert seen == {
        "guardrailIdentifier": "gr-1",
        "guardrailVersion": "2",
        "source": "INPUT",
        "content": [{"text": {"text": "content"}}],
        "outputScope": "FULL",
    }


def test_invoke_guardrail_checks_uses_current_sdk_shape() -> None:
    seen = {}

    @shaped("bedrock-runtime")
    class _Client:
        def invoke_guardrail_checks(self, **kwargs):
            seen.update(kwargs)
            return {"results": {}}

    response = invoke_guardrail_checks(
        region="us-west-2",
        messages=[{"role": "user", "content": [{"text": "hello"}]}],
        content_categories=("VIOLENCE",),
        prompt_attack_categories=("JAILBREAK", "PROMPT_INJECTION"),
        sensitive_information_entities=("EMAIL",),
        client_factory=lambda _region: _Client(),
    )
    assert response == {"results": {}}
    assert seen == {
        "checks": {
            "contentFilter": {"categories": [{"category": "VIOLENCE"}]},
            "promptAttack": {
                "categories": [
                    {"category": "JAILBREAK"},
                    {"category": "PROMPT_INJECTION"},
                ]
            },
            "sensitiveInformation": {"entities": [{"type": "EMAIL"}]},
        },
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
    }


def test_account_enforcement_reuses_the_single_existing_configuration() -> None:
    calls = []

    class _Paginator:
        def paginate(self):
            yield {
                "guardrailsConfig": [
                    {
                        "configId": "cfg-1",
                        "guardrailId": "gr-1",
                        "guardrailVersion": "2",
                    }
                ]
            }

    @shaped("bedrock")
    class _Client:
        def get_paginator(self, operation_name):
            assert operation_name == "list_enforced_guardrails_configuration"
            return _Paginator()

        def put_enforced_guardrail_configuration(self, **kwargs):
            calls.append(kwargs)
            return {"configId": "cfg-1"}

    result = converge_account_enforcement(
        _Client(),
        AccountEnforcementBinding("gr-1", "2", ("model-a", "model-a")),
    )
    assert result == "cfg-1"
    assert calls == [
        {
            "configId": "cfg-1",
            "guardrailInferenceConfig": {
                "guardrailIdentifier": "gr-1",
                "guardrailVersion": "2",
                "selectiveContentGuarding": {
                    "system": "COMPREHENSIVE",
                    "messages": "COMPREHENSIVE",
                },
                "modelEnforcement": {
                    "includedModels": ["model-a"],
                    "excludedModels": [],
                },
            },
        }
    ]


def test_account_enforcement_refuses_singleton_takeover() -> None:
    class _Paginator:
        def paginate(self):
            yield {
                "guardrailsConfig": [
                    {
                        "configId": "cfg-other",
                        "guardrailId": "gr-other",
                        "guardrailVersion": "1",
                    }
                ]
            }

    class _Client:
        def get_paginator(self, _operation_name):
            return _Paginator()

    with pytest.raises(RuntimeError, match="another guardrail/version"):
        converge_account_enforcement(
            _Client(),
            AccountEnforcementBinding("gr-1", "2", ("model-a",)),
        )


def test_account_enforcement_delete_reverifies_exact_owner() -> None:
    calls = []

    class _Paginator:
        def paginate(self):
            yield {
                "guardrailsConfig": [
                    {
                        "configId": "cfg-1",
                        "guardrailId": "gr-1",
                        "guardrailVersion": "2",
                    }
                ]
            }

    @shaped("bedrock")
    class _Client:
        def get_paginator(self, _operation_name):
            return _Paginator()

        def delete_enforced_guardrail_configuration(self, **kwargs):
            calls.append(kwargs)

    delete_account_enforcement(
        _Client(),
        "cfg-1",
        expected=AccountEnforcementBinding("gr-1", "2", ("model-a",)),
    )
    assert calls == [{"configId": "cfg-1"}]


def test_account_enforcement_delete_refuses_owner_drift() -> None:
    class _Paginator:
        def paginate(self):
            yield {
                "guardrailsConfig": [
                    {
                        "configId": "cfg-1",
                        "guardrailId": "gr-other",
                        "guardrailVersion": "1",
                    }
                ]
            }

    class _Client:
        def get_paginator(self, _operation_name):
            return _Paginator()

    with pytest.raises(RuntimeError, match="another guardrail"):
        delete_account_enforcement(
            _Client(),
            "cfg-1",
            expected=AccountEnforcementBinding("gr-1", "2", ("model-a",)),
        )


def test_account_enforcement_accepts_documented_flat_response_with_stubber() -> None:
    client = botocore.session.get_session().create_client(
        "bedrock",
        region_name="us-west-2",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
    )
    expected_request = {
        "configId": "cfg-1",
        "guardrailInferenceConfig": {
            "guardrailIdentifier": "gr-1",
            "guardrailVersion": "2",
            "selectiveContentGuarding": {
                "system": "COMPREHENSIVE",
                "messages": "COMPREHENSIVE",
            },
            "modelEnforcement": {
                "includedModels": ["anthropic.model-v1:0"],
                "excludedModels": [],
            },
        },
    }
    with Stubber(client) as stubber:
        stubber.add_response(
            "list_enforced_guardrails_configuration",
            {
                "guardrailsConfig": [
                    {
                        "configId": "cfg-1",
                        "guardrailArn": ("arn:aws:bedrock:us-west-2:123456789012:guardrail/gr-1"),
                        "guardrailId": "gr-1",
                        "guardrailVersion": "2",
                        "modelEnforcement": {
                            "includedModels": ["anthropic.model-v1:0"],
                            "excludedModels": [],
                        },
                    }
                ]
            },
            {},
        )
        stubber.add_response(
            "put_enforced_guardrail_configuration",
            {"configId": "cfg-1"},
            expected_request,
        )
        assert (
            converge_account_enforcement(
                client,
                AccountEnforcementBinding(
                    "gr-1",
                    "2",
                    ("anthropic.model-v1:0",),
                ),
            )
            == "cfg-1"
        )


def test_installed_aws_sdk_models_contain_required_guardrail_shapes() -> None:
    session = botocore.session.get_session()
    bedrock = session.get_service_model("bedrock")
    runtime = session.get_service_model("bedrock-runtime")

    put = bedrock.operation_model("PutEnforcedGuardrailConfiguration").input_shape
    inference = put.members["guardrailInferenceConfig"]
    assert {
        "guardrailIdentifier",
        "guardrailVersion",
        "selectiveContentGuarding",
        "modelEnforcement",
    } <= set(inference.members)
    listed = (
        bedrock.operation_model("ListEnforcedGuardrailsConfiguration")
        .output_shape.members["guardrailsConfig"]
        .member
    )
    assert {
        "configId",
        "guardrailId",
        "guardrailVersion",
        "modelEnforcement",
    } <= set(listed.members)

    apply = runtime.operation_model("ApplyGuardrail").input_shape
    assert set(apply.members["outputScope"].enum) == {"INTERVENTIONS", "FULL"}
    checks = runtime.operation_model("InvokeGuardrailChecks").input_shape
    assert {"checks", "messages"} <= set(checks.members)
