from __future__ import annotations

import pytest

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def test_application_tag_proves_exact_resource_ownership() -> None:
    sweeper = ResourceSweeper("example-agent")

    sweeper._require_owned_tags(  # noqa: SLF001 - exercises the provider-proof boundary
        "ECR repository",
        "example-agent-hitl-api",
        [{"Key": "Application", "Value": "example-agent"}],
    )


def test_unrelated_application_tag_does_not_prove_ownership() -> None:
    sweeper = ResourceSweeper("example-agent")

    with pytest.raises(StepError, match="ownership is not verified"):
        sweeper._require_owned_tags(  # noqa: SLF001 - exercises the provider-proof boundary
            "ECR repository",
            "example-agent-hitl-api",
            {"application": "another-workload"},
        )
