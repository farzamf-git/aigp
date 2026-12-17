"""AWS DevOps Agent hook for Observability Triage (preview; plan WP X-12, risk 3).

Read-only: the adapter lists the agent space's recommendations; it never creates, updates or approves
anything. If the preview service is unavailable, the production profile fails closed and the demo
profile records ``devops_agent_unavailable``.
"""
from __future__ import annotations

import os
from typing import Literal, Protocol

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.aigp_agents.security_review import PreviewUnavailable, unavailable_or_raise

MAX_RECOMMENDATIONS = 10


class DevOpsRecommendation(ImmutableSchema):
    recommendation_id: str
    title: str = ""
    status: str = "UNKNOWN"
    priority: str = "UNKNOWN"


class DevOpsTriage(ImmutableSchema):
    status: Literal["read", "unavailable"]
    recommendations: tuple[DevOpsRecommendation, ...] = Field(default=(), max_length=MAX_RECOMMENDATIONS)
    reason: Literal["devops_agent_unavailable"] | None = None
    detail: str | None = None


class DevOpsAgentProvider(Protocol):
    def recommendations(self, limit: int) -> tuple[DevOpsRecommendation, ...]:
        """Return at most ``limit`` recommendations, or raise ``PreviewUnavailable``."""


def triage(provider: DevOpsAgentProvider, limit: int = 5) -> DevOpsTriage:
    limit = max(1, min(limit, MAX_RECOMMENDATIONS))
    try:
        items = provider.recommendations(limit)[:limit]
    except PreviewUnavailable as error:
        return DevOpsTriage(status="unavailable", reason=unavailable_or_raise("devops_agent", error),
                            detail=str(error)[:500])
    return DevOpsTriage(status="read", recommendations=items)


class FakeDevOpsAgentProvider:
    """Isolated rung: recorded recommendations, or unavailable when ``None`` is recorded."""

    def __init__(self, recorded: tuple[DevOpsRecommendation, ...] | None = None) -> None:
        self.recorded, self.calls = recorded, 0

    def recommendations(self, limit: int) -> tuple[DevOpsRecommendation, ...]:
        self.calls += 1
        if self.recorded is None:
            raise PreviewUnavailable("no recorded recommendations")
        return self.recorded[:limit]


class DevOpsAgentAdapter:
    """AWS DevOps Agent adapter: ``ListRecommendations`` for one agent space."""

    def __init__(self, agent_space_id: str | None, region: str | None, client: object | None = None) -> None:
        self._space, self._region, self._client = agent_space_id, region, client

    def recommendations(self, limit: int) -> tuple[DevOpsRecommendation, ...]:
        if not (self._space and self._region):
            raise PreviewUnavailable("AIGP_DEVOPS_AGENT_SPACE_ID and AIGP_DEVOPS_AGENT_REGION must be set")
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        from agentic_harness.shared.aws import sdk_config

        try:
            client = self._client or boto3.client("devops-agent", region_name=self._region, config=sdk_config(connect_timeout=3, read_timeout=10, max_attempts=2))
            page = client.list_recommendations(agentSpaceId=self._space, limit=limit)
        except (BotoCoreError, ClientError) as error:
            raise PreviewUnavailable(type(error).__name__) from error
        return tuple(DevOpsRecommendation(recommendation_id=item["recommendationId"], title=item.get("title", ""),
                                          status=item.get("status", "UNKNOWN"), priority=item.get("priority", "UNKNOWN"))
                     for item in page.get("recommendations", ()))


def default_provider() -> DevOpsAgentProvider:
    return DevOpsAgentAdapter(os.getenv("AIGP_DEVOPS_AGENT_SPACE_ID"), os.getenv("AIGP_DEVOPS_AGENT_REGION"))
