"""Production lifecycle profile."""

from agentic_harness_delivery.deployment.profiles.base import LifecycleProfile


def production_profile() -> LifecycleProfile:
    """Require authorization, evidence, drain, and immutable CD approval."""
    return LifecycleProfile(
        name="production",
        require_authorization=True,
        require_evidence=True,
        require_health_drain=True,
        require_approval=True,
        require_config_resolution=True,
        require_iam_port=True,
        require_traffic_drain=False,
        require_authenticated_principal=True,
    )
