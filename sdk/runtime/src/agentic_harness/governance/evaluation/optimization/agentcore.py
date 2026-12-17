"""Governed AgentCore recommendation and A/B-test mechanics."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.governance.evaluation.execution.jobs import JobRunner
from agentic_harness.governance.evaluation.optimization.models import (
    ABTestWinner,
    ConfigurationBundleRef,
    OptimizationApproval,
    OptimizationProposal,
    proposal_from_recommendation,
    select_ab_test_winner,
)
from agentic_harness.governance.evaluation.providers.names import managed_name


class OptimizationApprovalRequired(PermissionError):
    """Raised when an experiment lacks approval bound to its proposal digest."""


class AgentCoreOptimization:
    """Generate recommendations and start reviewed Gateway A/B tests."""

    def __init__(
        self,
        adapter: Any,
        *,
        run_job: JobRunner,
        name_prefix: str = "agentic",
        resource_tags: Mapping[str, str] | None = None,
        kms_key_arn: str | None = None,
        observe: Callable[[str, str], None] | None = None,
    ) -> None:
        self._adapter = adapter
        self._run_job = run_job
        self._name_prefix = name_prefix
        self._resource_tags = dict(resource_tags or {})
        self._kms_key_arn = kms_key_arn
        self._observe = observe

    def _event(self, operation: str, stage: str) -> None:
        if self._observe is not None:
            self._observe(operation, stage)

    def recommend_system_prompt(
        self,
        *,
        batch_evaluation_arn: str,
        bundle: ConfigurationBundleRef,
        system_prompt_json_path: str,
        evaluator_arns: tuple[str, ...] = (),
        sleep: Callable[[float], None] | None = None,
    ) -> OptimizationProposal:
        """Generate a proposal without mutating the active prompt."""

        name = managed_name(f"{self._name_prefix}_system_prompt_{int(time.time())}")

        def launch() -> str:
            config: dict[str, Any] = {
                "systemPrompt": {
                    "configurationBundle": {
                        "bundleArn": bundle.bundle_arn,
                        "versionId": bundle.version_id,
                        "systemPromptJsonPath": system_prompt_json_path,
                    }
                },
                "agentTraces": {"batchEvaluation": {"batchEvaluationArn": batch_evaluation_arn}},
            }
            if evaluator_arns:
                config["evaluationConfig"] = {
                    "evaluators": [{"evaluatorArn": arn} for arn in evaluator_arns]
                }
            request: dict[str, Any] = {
                "name": name,
                "type": "SYSTEM_PROMPT_RECOMMENDATION",
                "recommendationConfig": {"systemPromptRecommendationConfig": config},
                "tags": dict(self._resource_tags),
            }
            if self._kms_key_arn:
                request["kmsKeyArn"] = self._kms_key_arn
            response = self._adapter.start_recommendation(request)
            return str(response["recommendationId"])

        kwargs: dict[str, Any] = {
            "launch": launch,
            "poll": lambda identifier: self._adapter.get_recommendation(
                {"recommendationId": identifier}
            ),
            "status_of": lambda response: str(response.get("status", "")),
        }
        if sleep is not None:
            kwargs["sleep"] = sleep
        self._event("recommend", "start")
        terminal = self._run_job(**kwargs)
        self._event("recommend", "complete")
        return proposal_from_recommendation(terminal)

    def recommend_tool_descriptions(
        self,
        *,
        batch_evaluation_arn: str,
        bundle: ConfigurationBundleRef,
        tools: tuple[tuple[str, str], ...],
        evaluator_arns: tuple[str, ...] = (),
        sleep: Callable[[float], None] | None = None,
    ) -> OptimizationProposal:
        """Generate GA tool-description recommendations without mutating targets."""

        if not tools:
            raise ValueError("at least one tool description path is required")
        name = managed_name(f"{self._name_prefix}_tool_description_{int(time.time())}")

        def launch() -> str:
            config: dict[str, Any] = {
                "toolDescription": {
                    "configurationBundle": {
                        "bundleArn": bundle.bundle_arn,
                        "versionId": bundle.version_id,
                        "tools": [
                            {
                                "toolName": tool_name,
                                "toolDescriptionJsonPath": json_path,
                            }
                            for tool_name, json_path in tools
                        ],
                    }
                },
                "agentTraces": {"batchEvaluation": {"batchEvaluationArn": batch_evaluation_arn}},
            }
            if evaluator_arns:
                config["evaluationConfig"] = {
                    "evaluators": [{"evaluatorArn": arn} for arn in evaluator_arns]
                }
            request: dict[str, Any] = {
                "name": name,
                "type": "TOOL_DESCRIPTION_RECOMMENDATION",
                "recommendationConfig": {"toolDescriptionRecommendationConfig": config},
                "tags": dict(self._resource_tags),
            }
            if self._kms_key_arn:
                request["kmsKeyArn"] = self._kms_key_arn
            response = self._adapter.start_recommendation(request)
            return str(response["recommendationId"])

        kwargs: dict[str, Any] = {
            "launch": launch,
            "poll": lambda identifier: self._adapter.get_recommendation(
                {"recommendationId": identifier}
            ),
            "status_of": lambda response: str(response.get("status", "")),
        }
        if sleep is not None:
            kwargs["sleep"] = sleep
        self._event("recommend_tools", "start")
        terminal = self._run_job(**kwargs)
        self._event("recommend_tools", "complete")
        return proposal_from_recommendation(terminal)

    def start_ab_test(
        self,
        proposal: OptimizationProposal,
        approval: OptimizationApproval,
        *,
        gateway_arn: str,
        role_arn: str,
        online_evaluation_config_arn: str,
        control: ConfigurationBundleRef,
        target_paths: tuple[str, ...] = (),
        environment: str,
        control_target: str | None = None,
        treatment_target: str | None = None,
        treatment_online_evaluation_config_arn: str | None = None,
    ) -> str:
        """Start a reviewed experiment; never promote the winner."""

        if not approval.authorizes(
            proposal,
            gateway_arn=gateway_arn,
            environment=environment,
        ):
            raise OptimizationApprovalRequired(
                "approval is absent or does not authorize this proposal digest"
            )
        if proposal.configuration_bundle is None and treatment_target is None:
            raise ValueError("recommendation has no treatment configuration bundle")
        if (control_target is None) != (treatment_target is None):
            raise ValueError("control and treatment targets must be configured together")
        if control_target is None:
            control_config: dict[str, Any] = {
                "configurationBundle": {
                    "bundleArn": control.bundle_arn,
                    "bundleVersion": control.version_id,
                }
            }
            treatment_config: dict[str, Any] = {
                "configurationBundle": {
                    "bundleArn": proposal.configuration_bundle.bundle_arn,
                    "bundleVersion": proposal.configuration_bundle.version_id,
                }
            }
        else:
            control_config = {"target": {"name": control_target}}
            treatment_config = {"target": {"name": treatment_target}}
        request: dict[str, Any] = {
            "name": managed_name(f"{self._name_prefix}_optimization_{int(time.time())}"),
            "gatewayArn": gateway_arn,
            "variants": [
                {
                    "name": "C",
                    "weight": 50,
                    "variantConfiguration": control_config,
                },
                {
                    "name": "T1",
                    "weight": 50,
                    "variantConfiguration": treatment_config,
                },
            ],
            "evaluationConfig": {"onlineEvaluationConfigArn": online_evaluation_config_arn},
            "roleArn": role_arn,
            "enableOnCreate": True,
            "tags": {
                "proposalDigest": proposal.digest,
                "authorizationDecision": approval.authorization_decision_id,
                **self._resource_tags,
            },
        }
        if treatment_online_evaluation_config_arn:
            request["evaluationConfig"] = {
                "perVariantOnlineEvaluationConfig": [
                    {
                        "name": "C",
                        "onlineEvaluationConfigArn": online_evaluation_config_arn,
                    },
                    {
                        "name": "T1",
                        "onlineEvaluationConfigArn": treatment_online_evaluation_config_arn,
                    },
                ]
            }
        if target_paths:
            if len(target_paths) > 1:
                raise ValueError("AgentCore A/B testing supports one Gateway target path")
            request["gatewayFilter"] = {"targetPaths": list(target_paths)}
        self._event("ab_test", "start")
        terminal = self._run_job(
            launch=lambda: str(self._adapter.create_ab_test(request)["abTestId"]),
            poll=lambda identifier: self._adapter.get_ab_test({"abTestId": identifier}),
            status_of=lambda response: str(response.get("status", "")),
            success_states={"active"},
            failure_states={
                "create_failed",
                "update_failed",
                "delete_failed",
                "failed",
                "deleting",
            },
        )
        self._event("ab_test", "active")
        return str(terminal["abTestId"])

    def winner(
        self,
        ab_test_id: str,
        *,
        min_sample_size: int = 30,
        safety_floors: dict[str, float] | None = None,
    ) -> ABTestWinner | None:
        """Return an eligible winner without applying it."""

        response = self._adapter.get_ab_test({"abTestId": ab_test_id})
        winner = select_ab_test_winner(
            response,
            min_sample_size=min_sample_size,
            safety_floors=safety_floors,
        )
        self._event("ab_test", "winner" if winner is not None else "no_winner")
        return winner
