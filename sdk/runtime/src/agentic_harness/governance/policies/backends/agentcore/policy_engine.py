"""Ownership-focused AgentCore policy backend."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agentic_harness.governance.policies.backends.agentcore.control_plane import (
    ensure_policies,
    ensure_policy_engine,
    generate_policy_assets,
)
from agentic_harness.governance.policies.contracts import (
    CedarPolicySpec,
    DogwoodPolicySpec,
    GeneratedPolicyAssetSpec,
    PolicyGenerationSpec,
)

DeployablePolicy = CedarPolicySpec | DogwoodPolicySpec | GeneratedPolicyAssetSpec


class AgentCorePolicyBackend:
    """Converge native AgentCore policy engines and all GA definition kinds."""

    def __init__(self, *, region: str, client: Any | None = None) -> None:
        self._region = region
        self._client = client

    def ensure_engine(
        self,
        *,
        name: str,
        description: str,
        encryption_key_arn: str | None = None,
    ) -> dict:
        """Create or reuse a compatible native policy engine."""

        return ensure_policy_engine(
            name=name,
            region=self._region,
            description=description,
            encryption_key_arn=encryption_key_arn,
            client=self._client,
        )

    def converge(
        self,
        *,
        policy_engine_id: str,
        policies: Iterable[DeployablePolicy],
    ) -> list[dict]:
        """Create/update definitions and wait for ACTIVE validation state."""

        return ensure_policies(
            policy_engine_id=policy_engine_id,
            policies=policies,
            region=self._region,
            client=self._client,
        )

    def generate(
        self,
        *,
        policy_engine_id: str,
        generation: PolicyGenerationSpec,
    ) -> tuple[dict, list[dict]]:
        """Generate candidate assets; never deploy or activate them implicitly."""

        return generate_policy_assets(
            policy_engine_id=policy_engine_id,
            generation=generation,
            region=self._region,
            client=self._client,
        )
