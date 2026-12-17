"""Configurable profile policies and probe selectors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agentic_harness_testing.contracts import ProbeDefinition, ProbeRequirement
from agentic_harness_testing.planning.errors import SelectionError


@dataclass(frozen=True, slots=True)
class ProfilePolicy:
    """Provider-neutral rule for selecting probes by declared phase."""

    name: str
    include_phases: frozenset[str] | None = None
    exclude_phases: frozenset[str] = frozenset()
    include_optional: bool = False

    def includes_phase(self, probe: ProbeDefinition) -> bool:
        """Return whether the probe's phase is permitted by this profile."""

        if probe.phase in self.exclude_phases:
            return False
        if self.include_phases is not None and probe.phase not in self.include_phases:
            return False
        return True

    def includes(self, probe: ProbeDefinition, *, explicitly_selected: bool = False) -> bool:
        """Return whether ``probe`` is a seed for this profile."""

        if not self.includes_phase(probe):
            return False
        if explicitly_selected:
            return True
        return self.include_optional or probe.requirement is ProbeRequirement.REQUIRED


_CLEANUP_PHASES = frozenset({"cleanup-soft", "cleanup-hard", "residual-audit"})
_LOCAL_PHASES = frozenset({"contracts", "architecture", "local", "integration"})

DEFAULT_PROFILES: Mapping[str, ProfilePolicy] = MappingProxyType(
    {
        "local": ProfilePolicy("local", _LOCAL_PHASES),
        "container": ProfilePolicy("container", _LOCAL_PHASES | {"container"}),
        "preflight": ProfilePolicy(
            "preflight",
            _LOCAL_PHASES | {"container", "preflight"},
        ),
        "deployment-contract": ProfilePolicy(
            "deployment-contract",
            _LOCAL_PHASES | {"container", "preflight", "artifact"},
        ),
        "capability-live": ProfilePolicy(
            "capability-live",
            exclude_phases=_CLEANUP_PHASES,
        ),
        "plane-live": ProfilePolicy("plane-live", exclude_phases=_CLEANUP_PHASES),
        "verify-existing": ProfilePolicy(
            "verify-existing",
            frozenset({"verify-existing"}),
        ),
        "full": ProfilePolicy("full", exclude_phases=_CLEANUP_PHASES),
        "cleanup-soft": ProfilePolicy("cleanup-soft", frozenset({"cleanup-soft"})),
        "cleanup-hard": ProfilePolicy("cleanup-hard", frozenset({"cleanup-hard"})),
        "residual-audit": ProfilePolicy(
            "residual-audit",
            frozenset({"residual-audit"}),
        ),
    }
)


class ProfileRegistry:
    """Validated immutable profile-policy lookup."""

    def __init__(self, profiles: Mapping[str, ProfilePolicy] | None = None) -> None:
        configured = dict(DEFAULT_PROFILES if profiles is None else profiles)
        mismatched = sorted(key for key, policy in configured.items() if key != policy.name)
        if mismatched:
            raise SelectionError(f"profile keys do not match policy names: {mismatched}")
        self._profiles = MappingProxyType(dict(sorted(configured.items())))

    def get(self, name: str) -> ProfilePolicy:
        """Return a profile or fail with the available profile names."""

        try:
            return self._profiles[name]
        except KeyError as error:
            available = ", ".join(self._profiles)
            raise SelectionError(
                f"unknown profile {name!r}; available profiles: {available}"
            ) from error
