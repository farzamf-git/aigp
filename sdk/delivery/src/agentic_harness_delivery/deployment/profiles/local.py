"""Local/test lifecycle profile."""

from agentic_harness_delivery.deployment.profiles.base import LifecycleProfile


def local_profile() -> LifecycleProfile:
    """Return a profile that permits explicit no-op integration adapters."""
    return LifecycleProfile(
        name="local",
        require_authorization=False,
        require_evidence=False,
        require_health_drain=False,
        require_approval=False,
        require_config_resolution=False,
        require_iam_port=False,
        require_traffic_drain=False,
        require_authenticated_principal=False,
    )
