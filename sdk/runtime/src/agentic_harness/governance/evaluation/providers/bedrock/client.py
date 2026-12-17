"""Bedrock model-evaluation client contract and pass-through adapter."""

from agentic_harness.governance.evaluation.providers.agentcore.client import (
    BedrockEvaluationAdapter,
    BedrockEvaluationClient,
)

__all__ = ["BedrockEvaluationAdapter", "BedrockEvaluationClient"]
