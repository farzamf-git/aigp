"""Bedrock model-evaluation provider."""

from agentic_harness.governance.evaluation.providers.bedrock.client import (
    BedrockEvaluationAdapter,
    BedrockEvaluationClient,
)
from agentic_harness.governance.evaluation.providers.bedrock.jobs import (
    BedrockEvaluationJobSpec,
    ScoreFetcher,
    run_bedrock_evaluation_job,
)

__all__ = [
    "BedrockEvaluationAdapter",
    "BedrockEvaluationClient",
    "BedrockEvaluationJobSpec",
    "ScoreFetcher",
    "run_bedrock_evaluation_job",
]
