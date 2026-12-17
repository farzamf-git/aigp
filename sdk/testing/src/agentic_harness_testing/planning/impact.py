"""Capability-aware change impact and bounded provider-live canary planning."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from fnmatch import fnmatchcase
from heapq import heapify, heappop, heappush
from pathlib import PurePosixPath

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_testing.catalog import validate_catalog
from agentic_harness_testing.contracts import CapabilityCatalog
from agentic_harness_testing.planning.errors import SelectionError
from agentic_harness_testing.planning.fingerprints import stable_fingerprint
from agentic_harness_testing.planning.graph import DependencyGraph

_SHARED_TESTING_PATTERNS = (
    "sdk/testing/src/agentic_harness_testing/**",
    "sdk/testing/src/agentic_harness_testing/schemas/**",
    "sdk/testing/pyproject.toml",
)
_DEPLOYMENT_CONFIG_PREFIXES = (
    ".github/workflows/",
    "cloudformation/",
    "config/",
    "configs/",
    "deploy/",
    "iac/",
    "infra/",
    "infrastructure/",
    "scripts/deploy",
)
_CONSERVATIVE_CAPABILITIES = ("config", "deployment", "iam")


class ChangeImpactReport(ImmutableSchema):
    """Immutable, content-addressed capability and canary selection."""

    schema_version: str = Field(default="1", pattern=r"^1$")
    changed_paths: tuple[str, ...]
    directly_affected_capabilities: tuple[str, ...]
    dependent_consumer_capabilities: tuple[str, ...]
    selected_capabilities: tuple[str, ...]
    selected_probe_ids: tuple[str, ...]
    live_canary_capabilities: tuple[str, ...]
    provider_live_requirement_ids: tuple[str, ...]
    required_provider_live_requirement_ids: tuple[str, ...]
    live_canaries_required: bool
    conservative_expansion_reasons: tuple[str, ...] = ()

    @property
    def digest(self) -> str:
        """Return a stable digest over every material planning input and result."""

        return stable_fingerprint(self)

    @property
    def direct_capabilities(self) -> tuple[str, ...]:
        """Compatibility shorthand for directly affected capabilities."""

        return self.directly_affected_capabilities

    @property
    def dependent_consumers(self) -> tuple[str, ...]:
        """Compatibility shorthand for downstream affected consumers."""

        return self.dependent_consumer_capabilities

    @property
    def selected_probes(self) -> tuple[str, ...]:
        """Compatibility shorthand for selected probe identifiers."""

        return self.selected_probe_ids

    @property
    def requires_live_canaries(self) -> bool:
        """Return whether at least one selected provider-live proof is required."""

        return self.live_canaries_required


class CapabilityImpactPlanner:
    """Select deterministic capability probes and bounded live canaries from paths."""

    def __init__(
        self,
        catalog: CapabilityCatalog,
        *,
        capability_dependencies: Mapping[str, Iterable[str]],
    ) -> None:
        self._catalog = validate_catalog(catalog)
        self._manifests = {manifest.capability: manifest for manifest in self._catalog.manifests}
        catalog_capabilities = set(self._manifests)
        graph_capabilities = set(capability_dependencies)
        missing = sorted(catalog_capabilities - graph_capabilities)
        extra = sorted(graph_capabilities - catalog_capabilities)
        if missing or extra:
            raise SelectionError(
                "capability dependency graph must exactly match the catalog; "
                f"missing={missing}, extra={extra}"
            )

        combined_dependencies = {
            capability: set(dependencies)
            for capability, dependencies in capability_dependencies.items()
        }
        for manifest in self._catalog.manifests:
            for edge in manifest.integration_edges:
                combined_dependencies[edge.consumer].add(edge.provider)
        self._capability_graph = DependencyGraph(combined_dependencies)
        self._consumers = self._build_consumer_index(combined_dependencies)

        self._probe_capability: dict[str, str] = {}
        probe_dependencies: dict[str, tuple[str, ...]] = {}
        for manifest in self._catalog.manifests:
            for probe in manifest.probes:
                self._probe_capability[probe.probe_id] = manifest.capability
                probe_dependencies[probe.probe_id] = probe.dependencies
        self._probe_dependencies = probe_dependencies
        self._probe_graph = DependencyGraph(probe_dependencies)

    def plan(self, changed_paths: Sequence[str]) -> ChangeImpactReport:
        """Plan capability and provider-live coverage for repository-relative paths."""

        normalized_paths = _normalize_changed_paths(changed_paths)
        direct, reasons = self._direct_capabilities(normalized_paths)
        dependent_consumers = self._dependent_consumers(direct)
        affected = direct | dependent_consumers
        selected_capabilities, selected_probe_ids = self._executable_selection(affected)
        (
            live_capabilities,
            requirement_ids,
            required_requirement_ids,
        ) = self._bounded_live_canaries(affected)

        capability_order = self._capability_graph.topological_order()
        return ChangeImpactReport(
            changed_paths=normalized_paths,
            directly_affected_capabilities=_ordered_subset(capability_order, direct),
            dependent_consumer_capabilities=_ordered_subset(
                capability_order,
                dependent_consumers,
            ),
            selected_capabilities=selected_capabilities,
            selected_probe_ids=selected_probe_ids,
            live_canary_capabilities=live_capabilities,
            provider_live_requirement_ids=requirement_ids,
            required_provider_live_requirement_ids=required_requirement_ids,
            live_canaries_required=bool(required_requirement_ids),
            conservative_expansion_reasons=tuple(sorted(reasons)),
        )

    def analyze(self, changed_paths: Sequence[str]) -> ChangeImpactReport:
        """Alias for callers that describe planning as impact analysis."""

        return self.plan(changed_paths)

    def _direct_capabilities(
        self,
        changed_paths: tuple[str, ...],
    ) -> tuple[set[str], set[str]]:
        direct: set[str] = set()
        reasons: set[str] = set()
        shared_testing_change = any(
            _matches_any(path, _SHARED_TESTING_PATTERNS) for path in changed_paths
        )
        if shared_testing_change:
            direct.update(self._manifests)
            reasons.add("shared-testing-engine-or-schema")

        unmatched_paths: list[str] = []
        for path in changed_paths:
            matched = {
                capability
                for capability, manifest in self._manifests.items()
                if _matches_any(path, manifest.fingerprint_paths)
            }
            direct.update(matched)
            if not matched and not _matches_any(path, _SHARED_TESTING_PATTERNS):
                unmatched_paths.append(path)

        if any(_is_deployment_or_config_path(path) for path in unmatched_paths):
            direct.update(
                capability
                for capability in _CONSERVATIVE_CAPABILITIES
                if capability in self._manifests
            )
            reasons.add("unknown-deployment-or-config-path")
        return direct, reasons

    def _dependent_consumers(self, direct: set[str]) -> set[str]:
        consumers: set[str] = set()
        pending = list(sorted(direct, reverse=True))
        while pending:
            provider = pending.pop()
            for consumer in self._consumers[provider]:
                if consumer in direct or consumer in consumers:
                    continue
                consumers.add(consumer)
                pending.append(consumer)
        return consumers

    def _executable_selection(
        self,
        affected: set[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        selected_capabilities = self._capability_graph.closure(affected)
        while True:
            probe_seeds = {
                probe.probe_id
                for capability in selected_capabilities
                for probe in self._manifests[capability].probes
            }
            selected_probe_ids = self._probe_graph.closure(probe_seeds)
            probe_capabilities = {
                self._probe_capability[probe_id] for probe_id in selected_probe_ids
            }
            expanded = self._capability_graph.closure(
                set(selected_capabilities) | probe_capabilities
            )
            if expanded == selected_capabilities:
                return selected_capabilities, self._ordered_probes(
                    selected_probe_ids,
                    selected_capabilities,
                )
            selected_capabilities = expanded

    def _ordered_probes(
        self,
        selected_probe_ids: tuple[str, ...],
        selected_capabilities: tuple[str, ...],
    ) -> tuple[str, ...]:
        selected = set(selected_probe_ids)
        capability_rank = {
            capability: index for index, capability in enumerate(selected_capabilities)
        }
        dependants: dict[str, list[str]] = {probe_id: [] for probe_id in selected}
        indegree: dict[str, int] = {}
        for probe_id in selected:
            dependencies = tuple(
                dependency
                for dependency in self._probe_dependencies[probe_id]
                if dependency in selected
            )
            indegree[probe_id] = len(dependencies)
            for dependency in dependencies:
                dependants[dependency].append(probe_id)

        def priority(probe_id: str) -> tuple[int, str]:
            return capability_rank[self._probe_capability[probe_id]], probe_id

        ready = [priority(probe_id) for probe_id, count in indegree.items() if count == 0]
        heapify(ready)
        ordered: list[str] = []
        while ready:
            _, probe_id = heappop(ready)
            ordered.append(probe_id)
            for dependant in sorted(dependants[probe_id], key=priority):
                indegree[dependant] -= 1
                if indegree[dependant] == 0:
                    heappush(ready, priority(dependant))
        if len(ordered) != len(selected):
            raise SelectionError("selected probe dependency graph contains a cycle")
        return tuple(ordered)

    def _bounded_live_canaries(
        self,
        affected: set[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        affected_order = _ordered_subset(
            self._capability_graph.topological_order(),
            affected,
        )
        all_requirements: list[str] = []
        required_requirements: list[str] = []
        live_capabilities: list[str] = []
        for capability in affected_order:
            requirements = sorted(
                self._manifests[capability].provider_live_requirements,
                key=lambda requirement: requirement.requirement_id,
            )
            all_requirements.extend(requirement.requirement_id for requirement in requirements)
            required = tuple(
                requirement.requirement_id for requirement in requirements if requirement.required
            )
            required_requirements.extend(required)
            if required:
                live_capabilities.append(capability)
        return (
            tuple(live_capabilities),
            tuple(all_requirements),
            tuple(required_requirements),
        )

    @staticmethod
    def _build_consumer_index(
        dependencies: Mapping[str, Iterable[str]],
    ) -> dict[str, tuple[str, ...]]:
        consumers: dict[str, set[str]] = {capability: set() for capability in dependencies}
        for consumer, providers in dependencies.items():
            for provider in providers:
                consumers[provider].add(consumer)
        return {
            capability: tuple(sorted(values)) for capability, values in sorted(consumers.items())
        }


CapabilityChangeImpactPlanner = CapabilityImpactPlanner


def plan_change_impact(
    catalog: CapabilityCatalog,
    *,
    capability_dependencies: Mapping[str, Iterable[str]],
    changed_paths: Sequence[str],
) -> ChangeImpactReport:
    """Convenience entry point for one deterministic impact calculation."""

    return CapabilityImpactPlanner(
        catalog,
        capability_dependencies=capability_dependencies,
    ).plan(changed_paths)


def _normalize_changed_paths(changed_paths: Sequence[str]) -> tuple[str, ...]:
    normalized: set[str] = set()
    for raw_path in changed_paths:
        candidate = str(raw_path).replace("\\", "/")
        while candidate.startswith("./"):
            candidate = candidate[2:]
        path = PurePosixPath(candidate)
        if not candidate or candidate == "." or path.is_absolute() or ".." in path.parts:
            raise ValueError(f"changed paths must be safe repository-relative paths: {raw_path!r}")
        normalized.add(path.as_posix())
    return tuple(sorted(normalized))


def _matches_any(path: str, patterns: Sequence[str]) -> bool:
    return any(
        fnmatchcase(path, pattern)
        or (pattern.endswith("/**") and path == pattern.removesuffix("/**"))
        for pattern in patterns
    )


def _is_deployment_or_config_path(path: str) -> bool:
    lowered = path.lower()
    return lowered.startswith(_DEPLOYMENT_CONFIG_PREFIXES) or lowered.startswith(
        ("buildspec.", "template.")
    )


def _ordered_subset(order: Sequence[str], selected: set[str]) -> tuple[str, ...]:
    return tuple(item for item in order if item in selected)


__all__ = [
    "CapabilityChangeImpactPlanner",
    "CapabilityImpactPlanner",
    "ChangeImpactReport",
    "plan_change_impact",
]
