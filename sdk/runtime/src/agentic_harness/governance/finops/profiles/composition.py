"""Named backend selections for standalone and production compositions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class FinOpsProfile:
    """One portable selection of enforcement, ledger, and usage providers."""

    name: str
    enforcement_mode: Literal["observe", "warn", "enforce"]
    ledger_backend: Literal["memory", "dynamodb"]
    usage_sink: Literal["memory", "firehose", "outbox"]
    requires_aws: bool


STANDALONE_FINOPS_PROFILE = FinOpsProfile(
    name="standalone",
    enforcement_mode="observe",
    ledger_backend="memory",
    usage_sink="memory",
    requires_aws=False,
)

PRODUCTION_FINOPS_PROFILE = FinOpsProfile(
    name="production",
    enforcement_mode="enforce",
    ledger_backend="dynamodb",
    usage_sink="outbox",
    requires_aws=True,
)

__all__ = [
    "FinOpsProfile",
    "PRODUCTION_FINOPS_PROFILE",
    "STANDALONE_FINOPS_PROFILE",
]
