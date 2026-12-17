"""Ownership-focused native AgentCore Gateway traffic backend."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agentic_harness.governance.policies.backends.agentcore.control_plane import (
    ensure_gateway_rate_limits,
)
from agentic_harness.governance.policies.contracts import GatewayRateLimitPolicy


class AgentCoreTrafficBackend:
    """Converge native Gateway request/token/connection limits."""

    def __init__(self, *, region: str, client: Any | None = None) -> None:
        self._region = region
        self._client = client

    def converge(
        self,
        *,
        gateway_id: str,
        policies: Iterable[GatewayRateLimitPolicy],
    ) -> list[dict]:
        """Create/update only these owned IDs and preserve unrelated limits."""

        return ensure_gateway_rate_limits(
            gateway_id=gateway_id,
            policies=policies,
            region=self._region,
            client=self._client,
        )
