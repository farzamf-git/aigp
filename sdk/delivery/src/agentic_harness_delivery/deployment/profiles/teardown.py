"""Canonical teardown profiles."""

from agentic_harness_delivery.deployment.profiles.base import LifecycleProfile


def soft_teardown_profile() -> LifecycleProfile:
    """Soft teardown: authorize and observe without requiring a CD promotion."""
    return LifecycleProfile(
        name="soft-teardown",
        require_authorization=True,
        require_evidence=True,
        require_health_drain=True,
        require_approval=False,
        require_config_resolution=True,
        require_iam_port=True,
        require_traffic_drain=True,
        require_authenticated_principal=True,
    )


def hard_teardown_profile() -> LifecycleProfile:
    """Hard teardown: require every governance integration."""
    return LifecycleProfile(
        name="hard-teardown",
        require_authorization=True,
        require_evidence=True,
        require_health_drain=True,
        require_approval=True,
        require_config_resolution=True,
        require_iam_port=True,
        require_traffic_drain=True,
        require_authenticated_principal=True,
    )
