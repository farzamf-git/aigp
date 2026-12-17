"""Guardrail-owned descriptors for AgentCore Policy integration.

AgentCore Policy owns rendering and authorization effects. This module owns
only safety-check semantics that a policy adapter may consume.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from agentic_harness.shared.contracts import SafeReference


class AgentCoreSafeguard(StrEnum):
    """Safeguards currently accepted by AgentCore guardrails-in-policy."""

    CONTENT_FILTER = "ContentFilter"
    PROMPT_ATTACK = "PromptAttack"
    SENSITIVE_INFORMATION = "SensitiveInformation"


_SUPPORTED_REGIONS = frozenset(
    {
        "us-east-1",
        "us-east-2",
        "us-west-2",
        "ap-northeast-1",
        "ap-southeast-2",
        "eu-west-2",
        "eu-north-1",
    }
)
_CONTENT_CATEGORIES = frozenset({"VIOLENCE", "HATE", "SEXUAL", "MISCONDUCT", "INSULTS"})
_PROMPT_ATTACK_CATEGORIES = frozenset(
    {
        "JAILBREAK",
        "PROMPT_INJECTION",
        "PROMPT_LEAKAGE",
    }
)
_SENSITIVE_INFORMATION_ENTITIES = frozenset(
    {
        "ADDRESS",
        "AGE",
        "AWS_ACCESS_KEY",
        "AWS_SECRET_KEY",
        "CA_HEALTH_NUMBER",
        "CA_SOCIAL_INSURANCE_NUMBER",
        "CREDIT_DEBIT_CARD_CVV",
        "CREDIT_DEBIT_CARD_EXPIRY",
        "CREDIT_DEBIT_CARD_NUMBER",
        "DRIVER_ID",
        "EMAIL",
        "INTERNATIONAL_BANK_ACCOUNT_NUMBER",
        "IP_ADDRESS",
        "LICENSE_PLATE",
        "MAC_ADDRESS",
        "NAME",
        "PASSWORD",
        "PHONE",
        "PIN",
        "SWIFT_CODE",
        "UK_NATIONAL_HEALTH_SERVICE_NUMBER",
        "UK_NATIONAL_INSURANCE_NUMBER",
        "UK_UNIQUE_TAXPAYER_REFERENCE_NUMBER",
        "URL",
        "USERNAME",
        "US_BANK_ACCOUNT_NUMBER",
        "US_BANK_ROUTING_NUMBER",
        "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER",
        "US_PASSPORT_NUMBER",
        "US_SOCIAL_SECURITY_NUMBER",
        "VEHICLE_IDENTIFICATION_NUMBER",
    }
)
_CONTEXT_PATH_PATTERN = re.compile(
    r"^context\.(?:input|output)(?:\.[A-Za-z_][A-Za-z0-9_]*|\[\*\])*$"
)


@dataclass(frozen=True)
class AgentCorePolicyGuardrailCheck:
    """Safety-check descriptor consumed by an AgentCore Policy renderer."""

    safeguard: AgentCoreSafeguard
    categories: tuple[str, ...]
    context_paths: tuple[str, ...]
    threshold: float

    def validate(self, *, region: str) -> None:
        """Validate the descriptor against the GA service contract."""

        if region not in _SUPPORTED_REGIONS:
            raise ValueError(f"AgentCore policy guardrails are not supported in {region}")
        if not self.categories:
            raise ValueError("AgentCore policy guardrail check requires categories")
        if not self.context_paths:
            raise ValueError("AgentCore policy guardrail check requires context paths")
        if not 0 <= self.threshold <= 1:
            raise ValueError("AgentCore policy guardrail threshold must be between 0 and 1")
        if any(not _CONTEXT_PATH_PATTERN.fullmatch(path) for path in self.context_paths):
            raise ValueError(
                "AgentCore policy guardrail paths must be exact safe "
                "context.input/context.output paths; optional chaining is not "
                "part of the deployed Dogwood grammar"
            )
        category_set = set(self.categories)
        if self.safeguard is AgentCoreSafeguard.CONTENT_FILTER:
            invalid = category_set - _CONTENT_CATEGORIES
            if invalid:
                raise ValueError(f"unsupported ContentFilter categories: {sorted(invalid)}")
        elif self.safeguard is AgentCoreSafeguard.PROMPT_ATTACK:
            invalid = category_set - _PROMPT_ATTACK_CATEGORIES
            if invalid:
                raise ValueError(f"unsupported PromptAttack categories: {sorted(invalid)}")
        else:
            invalid = category_set - _SENSITIVE_INFORMATION_ENTITIES
            if invalid:
                raise ValueError(f"unsupported SensitiveInformation entities: {sorted(invalid)}")

    def as_dogwood_checks(self, *, region: str) -> tuple[str, ...]:
        """Render validated native guardrail function calls for AgentCore Policy.

        Guardrails owns the supported safety semantics and exact function
        arguments. The Policies capability still owns the surrounding Dogwood
        policy, effect, rollout mode, and control-plane materialization.
        """

        self.validate(region=region)
        threshold = format(self.threshold, ".6g")
        categories = ", ".join(f'"{category}"' for category in self.categories)
        paths = ", ".join(self.context_paths)
        result = f"BedrockGuardrails::{self.safeguard.value}([{categories}], [{paths}])"
        if len(self.categories) == 1:
            score = f'{result}["{self.categories[0]}"].confidenceScore'
        else:
            score = f"{result}.maxConfidenceScore()"
        return (f'{score}.greaterThanOrEqual(decimal("{threshold}"))',)

    @staticmethod
    def required_iam_actions() -> tuple[str, ...]:
        """Return the gateway execution-role permission required by FAS."""

        return ("bedrock:InvokeGuardrailChecks",)


def invoke_guardrail_checks(
    *,
    region: str,
    messages: list[dict[str, Any]],
    content_categories: tuple[str, ...] = (),
    prompt_attack_categories: tuple[str, ...] = (),
    sensitive_information_entities: tuple[str, ...] = (),
    client_factory: Callable[[str], Any] | None = None,
    evidence: Any | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
) -> dict[str, Any]:
    """Run current inline Bedrock checks for non-native integration paths.

    AgentCore Policy calls this API through a forward access session. This
    direct adapter is for local probes, non-Gateway boundaries, and consumers
    that need the same managed checks without deploying a Guardrail resource.
    """

    checks: dict[str, Any] = {}
    if content_categories:
        invalid = set(content_categories) - _CONTENT_CATEGORIES
        if invalid:
            raise ValueError(f"unsupported ContentFilter categories: {sorted(invalid)}")
        checks["contentFilter"] = {
            "categories": [{"category": item} for item in dict.fromkeys(content_categories)]
        }
    if prompt_attack_categories:
        invalid = set(prompt_attack_categories) - _PROMPT_ATTACK_CATEGORIES
        if invalid:
            raise ValueError(f"unsupported PromptAttack categories: {sorted(invalid)}")
        checks["promptAttack"] = {
            "categories": [{"category": item} for item in dict.fromkeys(prompt_attack_categories)]
        }
    if sensitive_information_entities:
        invalid = set(sensitive_information_entities) - _SENSITIVE_INFORMATION_ENTITIES
        if invalid:
            raise ValueError(f"unsupported SensitiveInformation entities: {sorted(invalid)}")
        checks["sensitiveInformation"] = {
            "entities": [{"type": item} for item in dict.fromkeys(sensitive_information_entities)]
        }
    if not checks:
        raise ValueError("at least one inline guardrail check is required")
    if not messages:
        raise ValueError("InvokeGuardrailChecks requires at least one message")

    if client_factory is None:
        import boto3
        from botocore.config import Config

        def client_factory(selected_region: str):
            return boto3.client(
                "bedrock-runtime",
                region_name=selected_region,
                config=Config(retries={"mode": "standard", "max_attempts": 4}),
            )

    response = client_factory(region).invoke_guardrail_checks(
        checks=checks,
        messages=messages,
    )
    results = response.get("results") or {}
    finding_count = 0
    for safeguard in ("contentFilter", "promptAttack", "sensitiveInformation"):
        finding_count += len((results.get(safeguard) or {}).get("results") or ())
    if evidence is not None:
        evidence.evaluated(
            guardrail="agentcore-inline-checks",
            plane="agentcore-policy",
            stage="inline",
            action="evaluated",
            finding_count=finding_count,
            references=evidence_references,
        )
    return response


__all__ = [
    "AgentCorePolicyGuardrailCheck",
    "AgentCoreSafeguard",
    "invoke_guardrail_checks",
]
