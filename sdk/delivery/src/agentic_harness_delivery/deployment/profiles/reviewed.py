"""Opt-in governed profile requiring a prepared review checkpoint."""

from dataclasses import replace

from agentic_harness_delivery.deployment.profiles.base import LifecycleProfile
from agentic_harness_delivery.deployment.profiles.production import production_profile


def reviewed_profile() -> LifecycleProfile:
    return replace(production_profile(), name="reviewed", require_review=True)


__all__ = ["reviewed_profile"]
