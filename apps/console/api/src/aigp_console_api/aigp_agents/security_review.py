"""AWS Security Agent review hook (preview, us-east-1 only; plan WP X-12, gap 41, risk 3).

Read-only: the adapter lists the findings of an existing code review job; it never starts, changes or
remediates anything. The review is advisory and never gates. If the preview service is unavailable,
the production profile fails closed and the demo profile records ``security_review_unavailable``.
"""
from __future__ import annotations

import os
from typing import Literal, Protocol

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.demo_mode import require_demo

# The preview service runs only in us-east-1 (plan risk 3); this is a service fact, not a choice.
SECURITY_AGENT_REGION = "us-east-1"
MAX_FINDINGS = 50


class PreviewUnavailable(RuntimeError):
    """A preview AWS service is not configured, not reachable or refused the read."""


class SecurityFinding(ImmutableSchema):
    finding_id: str
    name: str = ""
    risk_level: str = "UNKNOWN"
    status: str = "UNKNOWN"
    confidence: str = "UNKNOWN"


class SecurityReview(ImmutableSchema):
    status: Literal["reviewed", "unavailable"]
    code_review_job_id: str
    findings: tuple[SecurityFinding, ...] = Field(default=(), max_length=MAX_FINDINGS)
    reason: Literal["security_review_unavailable"] | None = None
    detail: str | None = None

    @property
    def clear(self) -> bool:
        """Only a completed review with zero findings is clear; unavailable never is."""
        return self.status == "reviewed" and not self.findings


class SecurityReviewProvider(Protocol):
    def findings(self, code_review_job_id: str) -> tuple[SecurityFinding, ...]:
        """Return the job's findings, or raise ``PreviewUnavailable``."""


def unavailable_or_raise(kind: str, error: BaseException) -> str:
    """Production fails closed; the demo profile gets the reason code ``<kind>_unavailable`` to record."""
    try:
        require_demo(f"Recording {kind} unavailability")
    except RuntimeError:
        raise PreviewUnavailable(f"{kind} is unavailable: {error}") from error
    return f"{kind}_unavailable"


def review(provider: SecurityReviewProvider, code_review_job_id: str) -> SecurityReview:
    try:
        findings = provider.findings(code_review_job_id)
    except PreviewUnavailable as error:
        reason = unavailable_or_raise("security_review", error)
        return SecurityReview(status="unavailable", code_review_job_id=code_review_job_id, reason=reason,
                              detail=str(error)[:500])
    return SecurityReview(status="reviewed", code_review_job_id=code_review_job_id, findings=findings)


class FakeSecurityReviewProvider:
    """Isolated rung: recorded findings, or unavailable when none are recorded for the job."""

    def __init__(self, recorded: dict[str, tuple[SecurityFinding, ...]] | None = None) -> None:
        self.recorded, self.calls = dict(recorded or {}), []

    def findings(self, code_review_job_id: str) -> tuple[SecurityFinding, ...]:
        self.calls.append(code_review_job_id)
        if code_review_job_id not in self.recorded:
            raise PreviewUnavailable("no recorded review")
        return self.recorded[code_review_job_id]


class SecurityAgentReviewProvider:
    """AWS Security Agent adapter: ``ListFindings`` for one code review job in us-east-1."""

    def __init__(self, agent_space_id: str | None, client: object | None = None) -> None:
        self._space, self._client = agent_space_id, client

    def findings(self, code_review_job_id: str) -> tuple[SecurityFinding, ...]:
        if not self._space:
            raise PreviewUnavailable("AIGP_SECURITY_AGENT_SPACE_ID is not set")
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            client = self._client or _client()
            page = client.list_findings(agentSpaceId=self._space, codeReviewJobId=code_review_job_id,
                                        maxResults=MAX_FINDINGS)
        except (BotoCoreError, ClientError) as error:
            raise PreviewUnavailable(type(error).__name__) from error
        # shortcut: first page only (MAX_FINDINGS), enough for an advisory panel; paginate if reviews grow.
        return tuple(SecurityFinding(finding_id=item["findingId"], name=item.get("name", ""),
                                     risk_level=item.get("riskLevel", "UNKNOWN"), status=item.get("status", "UNKNOWN"),
                                     confidence=item.get("confidence", "UNKNOWN"))
                     for item in page.get("findingsSummaries", ()))


def _client():
    import boto3

    from agentic_harness.shared.aws import sdk_config

    return boto3.client("securityagent", region_name=SECURITY_AGENT_REGION,
                        config=sdk_config(connect_timeout=3, read_timeout=10, max_attempts=2))


def default_provider() -> SecurityReviewProvider:
    return SecurityAgentReviewProvider(os.getenv("AIGP_SECURITY_AGENT_SPACE_ID"))
