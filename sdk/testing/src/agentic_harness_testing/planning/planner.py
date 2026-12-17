"""Deterministic profile and selector planning over immutable contracts."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from agentic_harness_testing.catalog import validate_catalog
from agentic_harness_testing.contracts import (
    CapabilityCatalog,
    CertificationPlan,
    PlanRequest,
    ProbeDefinition,
)
from agentic_harness_testing.planning.errors import SelectionError
from agentic_harness_testing.planning.fingerprints import stable_fingerprint
from agentic_harness_testing.planning.graph import DependencyGraph
from agentic_harness_testing.planning.profiles import ProfilePolicy, ProfileRegistry


class DeterministicCertificationPlanner:
    """Create stable, dependency-complete plans without provider imports."""

    def __init__(
        self,
        catalog: CapabilityCatalog,
        *,
        capability_dependencies: Mapping[str, Iterable[str]],
        profiles: Mapping[str, ProfilePolicy] | None = None,
        artifact_fingerprints: Mapping[str, str] | None = None,
        engine_fingerprint: str | None = None,
        catalog_owners: Mapping[str, str] | None = None,
    ) -> None:
        self._catalog = validate_catalog(catalog, catalog_owners=catalog_owners)
        self._manifests = {manifest.capability: manifest for manifest in self._catalog.manifests}
        missing_graph_nodes = sorted(set(self._manifests) - set(capability_dependencies))
        extra_graph_nodes = sorted(set(capability_dependencies) - set(self._manifests))
        if missing_graph_nodes or extra_graph_nodes:
            raise SelectionError(
                "capability dependency graph must exactly match the catalog; "
                f"missing={missing_graph_nodes}, extra={extra_graph_nodes}"
            )
        self._capability_graph = DependencyGraph(capability_dependencies)
        self._profiles = ProfileRegistry(profiles)
        self._artifact_fingerprints = dict(sorted((artifact_fingerprints or {}).items()))
        self._engine_fingerprint = engine_fingerprint

        self._probes: dict[str, ProbeDefinition] = {}
        self._probe_capability: dict[str, str] = {}
        for manifest in self._catalog.manifests:
            for probe in manifest.probes:
                self._probes[probe.probe_id] = probe
                self._probe_capability[probe.probe_id] = manifest.capability
        self._probe_graph = DependencyGraph(
            {probe_id: probe.dependencies for probe_id, probe in self._probes.items()}
        )

    def plan(
        self,
        request: PlanRequest,
        *,
        capabilities: tuple[str, ...] = (),
        evidence: object | None = None,
    ) -> CertificationPlan:
        """Build a deterministic plan.

        ``evidence`` is accepted for compatibility with the public planner port;
        evidence-based invalidation belongs to a later execution workstream.
        """

        del evidence
        policy = self._profiles.get(request.profile)
        requested_capabilities = self._requested_capabilities(request, capabilities)
        capability_order = self._capability_graph.closure(requested_capabilities)
        included_capabilities = set(capability_order)

        seeds = self._profile_seeds(policy, included_capabilities)
        if request.selected_probe_ids:
            explicit = set(request.selected_probe_ids)
            unknown = sorted(explicit - self._probes.keys())
            if unknown:
                raise SelectionError(f"unknown selected probes: {unknown}")
            outside = sorted(
                probe_id
                for probe_id in explicit
                if self._probe_capability[probe_id] not in included_capabilities
            )
            if outside:
                raise SelectionError(
                    f"selected probes are outside the capability closure: {outside}"
                )
            matching = {
                probe_id
                for probe_id in explicit
                if policy.includes(
                    self._probes[probe_id],
                    explicitly_selected=True,
                )
            }
            missing_profile = sorted(explicit - matching)
            if missing_profile:
                raise SelectionError(
                    f"selected probes do not match profile {request.profile!r}: {missing_profile}"
                )
            seeds = matching

        seeds.update(self._required_edge_probes(policy, included_capabilities))
        probe_order = self._probe_graph.closure(seeds)
        capability_leaks = sorted(
            probe_id
            for probe_id in probe_order
            if self._probe_capability[probe_id] not in included_capabilities
        )
        if capability_leaks:
            raise SelectionError(
                "probe dependency closure escapes the selected capability closure "
                f"through probes: {capability_leaks}"
            )
        probes = tuple(self._probes[probe_id] for probe_id in probe_order)
        phase_leaks = sorted(probe.probe_id for probe in probes if not policy.includes_phase(probe))
        if phase_leaks:
            raise SelectionError(
                f"profile {request.profile!r} dependency closure crosses excluded "
                f"phases through probes: {phase_leaks}"
            )
        source_fingerprint = self._source_fingerprint(
            capability_order=capability_order,
            policy=policy,
            probes=probes,
        )
        plan_input_fingerprint = stable_fingerprint(
            {
                "request": request,
                "source_fingerprint": source_fingerprint,
                "probe_ids": probe_order,
            }
        )
        return CertificationPlan(
            plan_id=f"plan-{request.profile}-{plan_input_fingerprint[:16]}",
            request=request,
            probes=probes,
            source_fingerprint=source_fingerprint,
        )

    def _requested_capabilities(
        self,
        request: PlanRequest,
        capabilities: tuple[str, ...],
    ) -> tuple[str, ...]:
        requested = set(capabilities)
        if request.selected_probe_ids:
            unknown = sorted(set(request.selected_probe_ids) - self._probes.keys())
            if unknown:
                raise SelectionError(f"unknown selected probes: {unknown}")
            probe_capabilities = {
                self._probe_capability[probe_id] for probe_id in request.selected_probe_ids
            }
            if requested and not probe_capabilities.issubset(requested):
                outside = sorted(probe_capabilities - requested)
                raise SelectionError(
                    f"selected probes are outside requested capabilities: {outside}"
                )
            requested.update(probe_capabilities)
        if not requested:
            requested.update(self._manifests)
        return tuple(sorted(requested))

    def _profile_seeds(
        self,
        policy: ProfilePolicy,
        included_capabilities: set[str],
    ) -> set[str]:
        return {
            probe.probe_id
            for capability in included_capabilities
            for probe in self._manifests[capability].probes
            if policy.includes(probe)
        }

    def _required_edge_probes(
        self,
        policy: ProfilePolicy,
        included_capabilities: set[str],
    ) -> set[str]:
        return {
            edge.probe_id
            for manifest in self._catalog.manifests
            for edge in manifest.integration_edges
            if edge.required
            and edge.provider in included_capabilities
            and edge.consumer in included_capabilities
            and policy.includes_phase(self._probes[edge.probe_id])
        }

    def _source_fingerprint(
        self,
        *,
        capability_order: tuple[str, ...],
        policy: ProfilePolicy,
        probes: tuple[ProbeDefinition, ...],
    ) -> str:
        return stable_fingerprint(
            {
                "schema_version": "1",
                "capabilities": [self._manifests[capability] for capability in capability_order],
                "capability_dependencies": {
                    capability: self._capability_graph.dependencies_of(capability)
                    for capability in capability_order
                },
                "profile": {
                    "name": policy.name,
                    "include_phases": policy.include_phases,
                    "exclude_phases": policy.exclude_phases,
                    "include_optional": policy.include_optional,
                },
                "probes": probes,
                "artifact_fingerprints": {
                    capability: self._artifact_fingerprints.get(capability)
                    for capability in capability_order
                    if capability in self._artifact_fingerprints
                },
                "testing_engine_fingerprint": self._engine_fingerprint,
            }
        )
