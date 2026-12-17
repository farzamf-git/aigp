"""Health publication, fleet aggregation, and fail-closed routing decisions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agentic_harness.governance.health.contracts.models import (
    ComponentKind,
    ComponentRef,
    FleetHealthSummary,
    HealthFacet,
    HealthGateDecision,
    HealthPolicy,
    HealthProducerKind,
    HealthPromotionDecision,
    HealthScope,
    HealthSignal,
    HealthSnapshot,
    HealthStatus,
    validate_producer_facet,
)
from agentic_harness.governance.health.domain import aggregate_health, apply_dependency_health
from agentic_harness.governance.health.evidence import HealthEvidence
from agentic_harness.shared.contracts import SafeReference


class HealthService:
    def __init__(
        self,
        store,
        *,
        expected_components: tuple[ComponentRef, ...] = (),
        policy: HealthPolicy | None = None,
        event_hook=None,
        evidence: HealthEvidence | None = None,
        clock=None,
    ) -> None:
        self._store = store
        self._expected = {component.key: component for component in expected_components}
        scopes = {component.scope for component in expected_components}
        self._default_scope = (
            next(iter(scopes)) if len(scopes) == 1 else HealthScope() if not scopes else None
        )
        self._policy = policy or HealthPolicy()
        self._event_hook = event_hook or (lambda _name, _attributes: None)
        self._evidence = evidence
        self._clock = clock or (lambda: datetime.now(UTC))

    def publish(
        self,
        signal: HealthSignal,
        *,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> HealthSignal:
        validate_producer_facet(signal)
        self._store.put(signal)
        self._emit(
            "health.signal",
            {
                "facet": signal.facet.value,
                "status": signal.status.value,
                "source": signal.source,
                "reason_code": signal.reason_code,
                "component_id": signal.component.component_id,
                **signal.component.metric_dimensions(),
            },
        )
        if self._evidence is not None:
            self._evidence.signal(
                component_type=signal.component.kind.value,
                application=signal.component.scope.application_id,
                environment=signal.component.environment,
                region=signal.component.region,
                facet=signal.facet.value,
                status=signal.status.value,
                source=signal.source,
                reason_code=signal.reason_code,
                lifecycle=signal.facet in {HealthFacet.LIVENESS, HealthFacet.READINESS},
                references=evidence_references,
            )
        return signal

    def heartbeat(
        self,
        component: ComponentRef,
        *,
        source: str,
        ttl_seconds: int = 180,
        status: HealthStatus = HealthStatus.HEALTHY,
        reason_code: str = "OK",
        facet: HealthFacet = HealthFacet.LIVENESS,
        attributes: dict[str, str | int | float | bool] | None = None,
        producer_kind=None,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> HealthSignal:
        now = self._clock()
        return self.publish(
            HealthSignal(
                component=component,
                facet=facet,
                status=status,
                producer_kind=producer_kind or HealthProducerKind.CUSTOM,
                source=source,
                observed_at=now,
                expires_at=now + timedelta(seconds=ttl_seconds),
                reason_code=reason_code,
                attributes=attributes or {},
            ),
            evidence_references=evidence_references,
        )

    def snapshot(
        self,
        component: ComponentRef | str,
        *,
        scope: HealthScope | None = None,
    ) -> HealthSnapshot:
        resolved = self._resolve(component, scope=scope)
        return self._snapshot(resolved, visited=frozenset())

    def _snapshot(
        self,
        resolved: ComponentRef,
        *,
        visited: frozenset[str],
        own_signals: tuple[HealthSignal, ...] | None = None,
    ) -> HealthSnapshot:
        if resolved.key in visited:
            return aggregate_health(
                resolved,
                (),
                policy=self._policy,
                now=self._clock(),
            ).model_copy(update={"reason_codes": ("DEPENDENCY_CYCLE",)})
        policy = self._policy.model_copy(
            update={"critical_facets": self._policy.required_facets_for(resolved.kind)}
        )
        own = aggregate_health(
            resolved,
            self._store.signals(resolved) if own_signals is None else own_signals,
            policy=policy,
            now=self._clock(),
        )
        dependencies: dict[str, tuple[Any, HealthSnapshot]] = {}
        for dependency in resolved.dependencies:
            try:
                dependency_component = self._resolve(
                    dependency.component_id,
                    scope=resolved.scope,
                )
                dependency_snapshot = self._snapshot(
                    dependency_component,
                    visited=visited | {resolved.key},
                )
            except KeyError:
                dependency_component = ComponentRef(
                    component_id=dependency.component_id,
                    kind=ComponentKind.DEPENDENCY,
                    scope=resolved.scope,
                )
                dependency_snapshot = aggregate_health(
                    dependency_component,
                    (),
                    policy=self._policy.model_copy(
                        update={
                            "critical_facets": self._policy.required_facets_for(
                                ComponentKind.DEPENDENCY
                            )
                        }
                    ),
                    now=self._clock(),
                ).model_copy(update={"reason_codes": ("DEPENDENCY_NOT_REGISTERED",)})
            dependencies[dependency.component_id] = (
                dependency.criticality,
                dependency_snapshot,
            )
        return apply_dependency_health(own, dependencies)

    def snapshots(
        self,
        *,
        kind: ComponentKind | None = None,
        environment: str | None = None,
        scope: HealthScope | None = None,
    ) -> tuple[HealthSnapshot, ...]:
        selected_scope = self._require_scope(scope)
        components = {
            component.key: component for component in self._store.components(selected_scope)
        }
        components.update(self._expected)
        selected = [
            component
            for component in components.values()
            if (kind is None or component.kind is kind)
            and (environment is None or component.environment == environment)
            and component.scope == selected_scope
        ]
        return tuple(
            self.snapshot(component, scope=selected_scope)
            for component in sorted(selected, key=lambda x: x.logical_key)
        )

    def summary(
        self,
        *,
        kind: ComponentKind | None = None,
        environment: str | None = None,
        include_snapshots: bool = False,
        scope: HealthScope | None = None,
    ) -> FleetHealthSummary:
        snapshots = self.snapshots(
            kind=kind,
            environment=environment,
            scope=scope,
        )
        counts = {status: 0 for status in HealthStatus}
        serving_counts = {status: 0 for status in HealthStatus}
        advisory_counts = {status: 0 for status in HealthStatus}
        for snapshot in snapshots:
            counts[snapshot.status] += 1
            serving_counts[snapshot.effective_serving_status] += 1
            if snapshot.advisory_status is not None:
                advisory_counts[snapshot.advisory_status] += 1
        if counts[HealthStatus.UNHEALTHY]:
            status = HealthStatus.UNHEALTHY
        elif counts[HealthStatus.UNKNOWN]:
            status = HealthStatus.UNKNOWN
        elif counts[HealthStatus.DEGRADED] or counts[HealthStatus.DRAINING]:
            status = HealthStatus.DEGRADED
        elif counts[HealthStatus.BUSY]:
            status = HealthStatus.BUSY
        elif snapshots:
            status = HealthStatus.HEALTHY
        else:
            status = HealthStatus.UNKNOWN
        if serving_counts[HealthStatus.UNHEALTHY]:
            serving_status = HealthStatus.UNHEALTHY
        elif serving_counts[HealthStatus.UNKNOWN]:
            serving_status = HealthStatus.UNKNOWN
        elif serving_counts[HealthStatus.DRAINING]:
            serving_status = HealthStatus.DRAINING
        elif serving_counts[HealthStatus.DEGRADED]:
            serving_status = HealthStatus.DEGRADED
        elif serving_counts[HealthStatus.BUSY]:
            serving_status = HealthStatus.BUSY
        elif snapshots:
            serving_status = HealthStatus.HEALTHY
        else:
            serving_status = HealthStatus.UNKNOWN
        return FleetHealthSummary(
            generated_at=self._clock(),
            status=status,
            serving_status=serving_status,
            total=len(snapshots),
            counts=counts,
            serving_counts=serving_counts,
            advisory_counts=advisory_counts,
            alive=sum(snapshot.alive is True for snapshot in snapshots),
            ready=sum(snapshot.ready is True for snapshot in snapshots),
            routable=sum(snapshot.routable for snapshot in snapshots),
            unknown=counts[HealthStatus.UNKNOWN],
            snapshots=snapshots if include_snapshots else (),
        )

    def gate(
        self,
        component: ComponentRef | str,
        *,
        scope: HealthScope | None = None,
    ) -> HealthGateDecision:
        try:
            snapshot = self.snapshot(component, scope=scope)
        except KeyError:
            return HealthGateDecision(
                allowed=False,
                status=HealthStatus.UNKNOWN,
                reason="health-component-not-found",
            )
        now = self._clock()
        serving_status = snapshot.effective_serving_status
        bootstrap = (
            serving_status is HealthStatus.UNKNOWN
            and snapshot.component.bootstrap_until is not None
            and now < snapshot.component.bootstrap_until
            and self._policy.allow_bootstrap_routing
        )
        allowed = (
            bootstrap
            or serving_status is HealthStatus.HEALTHY
            or (
                serving_status is HealthStatus.DEGRADED
                and self._policy.allow_degraded_routing
            )
            or (serving_status is HealthStatus.BUSY and self._policy.allow_busy_routing)
        )
        return HealthGateDecision(
            allowed=allowed,
            status=serving_status,
            reason=(
                "health-route-bootstrap"
                if bootstrap
                else "health-route-allowed"
                if allowed
                else f"health-route-blocked-{serving_status.value}"
            ),
            component=snapshot.component,
            bootstrap=bootstrap,
        )

    def signals(
        self,
        component: ComponentRef | str,
        *,
        scope: HealthScope | None = None,
    ) -> tuple[HealthSignal, ...]:
        resolved = self._resolve(component, scope=scope)
        return tuple(
            sorted(
                self._store.signals(resolved),
                key=lambda item: (item.observed_at, item.facet.value, item.source),
                reverse=True,
            )
        )

    def promotion_gate(
        self,
        candidates: tuple[ComponentRef | str, ...],
        *,
        scope: HealthScope | None = None,
    ) -> HealthPromotionDecision:
        """Fail closed unless every exact candidate is ready and non-draining."""

        self._require_scope(scope)
        blocked: list[str] = []
        refs: list[str] = []
        for candidate in candidates:
            if not isinstance(candidate, ComponentRef):
                ref = str(candidate)
                refs.append(ref)
                blocked.append(ref)
                continue
            expected = self._expected.get(candidate.key, candidate)
            resolved = expected.model_copy(
                update={
                    "version": candidate.version,
                    "desired_version": candidate.desired_version,
                    "runtime_ref": candidate.runtime_ref or expected.runtime_ref,
                    "registry_ref": candidate.registry_ref or expected.registry_ref,
                    "target_ref": candidate.target_ref or expected.target_ref,
                }
            )
            ref = (
                f"{resolved.logical_key}@{resolved.version}"
                if resolved.version
                else resolved.logical_key
            )
            refs.append(ref)
            if not resolved.version or (
                resolved.desired_version is not None
                and resolved.desired_version != resolved.version
            ):
                blocked.append(ref)
                continue
            try:
                signals = tuple(
                    signal
                    for signal in self._store.signals(resolved)
                    if self._matches_candidate_signal(resolved, signal)
                )
                snapshot = self._snapshot(
                    resolved,
                    visited=frozenset(),
                    own_signals=signals,
                )
                if (
                    not snapshot.ready
                    or not snapshot.routable
                    or snapshot.effective_serving_status
                    in {
                        HealthStatus.UNKNOWN,
                        HealthStatus.UNHEALTHY,
                        HealthStatus.DRAINING,
                    }
                ):
                    blocked.append(ref)
            except KeyError:
                blocked.append(ref)
        return HealthPromotionDecision(
            allowed=not blocked,
            reason=("health-candidates-ready" if not blocked else "health-candidates-not-ready"),
            candidate_refs=tuple(refs),
            blocked_refs=tuple(blocked),
            observed_at=self._clock(),
        )

    @staticmethod
    def _matches_candidate_signal(candidate: ComponentRef, signal: HealthSignal) -> bool:
        """Keep only evidence that cannot contradict the immutable candidate.

        Runtime-self liveness/readiness must carry the exact deployed revision.
        External reachability probes may be version-neutral because they observe
        the named request path, but an explicitly different version or runtime
        reference is never admitted into the candidate snapshot.
        """

        observed = signal.component
        if observed.scope != candidate.scope or observed.logical_key != candidate.logical_key:
            return False
        if observed.version not in {None, candidate.version}:
            return False
        if signal.facet in {HealthFacet.LIVENESS, HealthFacet.READINESS}:
            if observed.version != candidate.version:
                return False
        if (
            candidate.runtime_ref
            and observed.runtime_ref is not None
            and observed.runtime_ref != candidate.runtime_ref
        ):
            return False
        return True

    def topology(self, *, scope: HealthScope | None = None) -> dict[str, Any]:
        selected_scope = self._require_scope(scope)
        snapshots = self.snapshots(scope=selected_scope)
        components = [snapshot.component for snapshot in snapshots]
        return {
            "scope": selected_scope.model_dump(mode="json"),
            "nodes": [
                {
                    **snapshot.component.model_dump(mode="json"),
                    "status": snapshot.status.value,
                }
                for snapshot in snapshots
            ],
            "edges": [
                {
                    "source": component.component_id,
                    "target": dependency.component_id,
                    "criticality": dependency.criticality.value,
                    "purpose": dependency.purpose,
                }
                for component in components
                for dependency in component.dependencies
            ],
        }

    def _resolve(
        self,
        component: ComponentRef | str,
        *,
        scope: HealthScope | None = None,
    ) -> ComponentRef:
        if isinstance(component, ComponentRef):
            return self._expected.get(component.key, component)
        selected_scope = self._require_scope(scope)
        candidates = {
            item.key: item
            for item in (
                *self._expected.values(),
                *self._store.components(selected_scope),
            )
            if item.scope == selected_scope
        }
        for item in candidates.values():
            if component in {
                item.key,
                item.component_id,
                item.target_ref,
                item.runtime_ref,
                item.registry_ref,
            }:
                return item
        raise KeyError(component)

    def _require_scope(self, scope: HealthScope | None) -> HealthScope:
        selected = scope or self._default_scope
        if selected is None:
            raise ValueError("an exact HealthScope is required for fleet queries")
        return selected

    def _emit(self, name: str, attributes: dict[str, Any]) -> None:
        try:
            self._event_hook(name, attributes)
        except Exception:
            return
