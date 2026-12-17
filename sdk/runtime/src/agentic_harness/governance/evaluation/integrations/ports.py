"""Optional cross-capability ports; Evaluation depends on behavior, not implementations."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Any, Protocol, runtime_checkable

from agentic_harness.governance.evaluation.contracts.models import EvaluationRun
from agentic_harness.governance.evaluation.execution.suite import SuiteResult
from agentic_harness.governance.evaluation.providers.chain import ProviderAttempt


@runtime_checkable
class IdentityScopeProvider(Protocol):
    """Bind a least-privilege system identity around model-backed evaluation."""

    def evaluation_scope(self) -> AbstractContextManager[Any]: ...


@runtime_checkable
class EvaluationObserver(Protocol):
    """Observe bounded lifecycle and provider events."""

    def provider_attempt(self, attempt: ProviderAttempt) -> None: ...

    def run_completed(self, run: EvaluationRun) -> None: ...


@runtime_checkable
class EvaluationHealthPublisher(Protocol):
    """Publish an expiring quality signal."""

    def publish_evaluation_health(self, result: SuiteResult) -> None: ...


@runtime_checkable
class EvaluationUsageRecorder(Protocol):
    """Record bounded provider use for FinOps attribution."""

    def record_evaluation_usage(
        self,
        *,
        provider: str,
        operation: str,
        outcome: str,
        quantities: Mapping[str, int | float],
    ) -> None: ...


@runtime_checkable
class EvaluationArtifactPublisher(Protocol):
    """Publish immutable reports to CI/CD without owning pipeline policy."""

    def publish_evaluation_artifacts(self, result: SuiteResult) -> None: ...


@runtime_checkable
class JudgeInference(Protocol):
    """Model-backed scoring seam owned by the Inference capability."""

    def judge(self, request: Mapping[str, Any]) -> Mapping[str, Any]: ...


@runtime_checkable
class RoutingEvidenceProjector(Protocol):
    """Project routing decisions into normalized, content-free trajectory evidence."""

    def project_routing_evidence(self, value: Any) -> tuple[Any, ...]: ...
