"""Deployment capability reporting adapter for IAM lifecycle operations."""

from __future__ import annotations

from typing import Protocol


class IamReporter(Protocol):
    """Minimal deployment narration port used by the lifecycle service."""

    def start(self, title: str, detail: str) -> None:
        """Start one operator-visible operation."""

    def success(self, message: str) -> None:
        """Report successful progress."""

    def warning(self, message: str) -> None:
        """Report a non-fatal condition."""


class NullIamReporter:
    """Silent reporter for libraries and tests."""

    def start(self, title: str, detail: str) -> None:
        """Ignore operation start."""

    def success(self, message: str) -> None:
        """Ignore success."""

    def warning(self, message: str) -> None:
        """Ignore warning."""


class DeploymentConsoleReporter:
    """Adapter to ``agentic_harness_delivery.deployment.console``."""

    def start(self, title: str, detail: str) -> None:
        """Narrate an operation through the Deployment capability."""

        from agentic_harness_delivery.deployment.console import step

        step(title, detail)

    def success(self, message: str) -> None:
        """Narrate success through the Deployment capability."""

        from agentic_harness_delivery.deployment.console import ok

        ok(message)

    def warning(self, message: str) -> None:
        """Narrate a warning through the Deployment capability."""

        from agentic_harness_delivery.deployment.console import warn

        warn(message)
