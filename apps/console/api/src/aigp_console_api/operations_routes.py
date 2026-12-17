"""Operations dashboard, insights, resource and human review routes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from aigp_console_api import (
    enterprise,
    enterprise_insights,
    operations,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import (
    utc_now,
)
from aigp_console_api.enterprise_insights_contracts import EnterpriseInsights
from aigp_console_api.operations_contracts import (
    HumanDecisionRequest,
    HumanDecisionResult,
    HumanReviewItem,
    OperationsDashboard,
    ResourceDetail,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def operations_reads(state, onboarding, access) -> SimpleNamespace:
    authorize_scope = access.authorize_scope
    permitted_scope = access.permitted_scope
    read_action = access.read_action
    authorized_applications = access.authorized_applications
    allocated_workspace = access.allocated_workspace
    allocated_permission = access.allocated_permission
    def fleet_projection(principal, history=False):
        read_action(principal, "fleet:read", "execute:read")
        items = enterprise.fleet(state, include_history=history)
        permitted = {
            pair: any(permitted_scope(principal, action, pair[0]) and permitted_scope(principal, action, pair[1])
                      for action in ("fleet:read", "execute:read"))
            for pair in {(item.application_ref, item.environment) for item in items}
        }
        return [item for item in items if permitted[(item.application_ref, item.environment)]]

    def operations_read(principal, application_ref=None, environment=None):
        read_action(principal, "fleet:read", "execute:read")
        actions = ("fleet:read", "execute:read")
        binding = allocated_workspace(principal, application_ref, environment, actions)
        if binding is not None:
            # Persisted catalogue records remain registration metadata, never
            # provider readiness, a deployed fleet or a measured heartbeat.
            permission = allocated_permission(binding)
            groups = ()
            if permission(principal, "registry:read", binding.scope_ref):
                from aigp_console_api.onboarding.platform import ENTRY_KIND, RegisteredService
                from aigp_console_api.operations_contracts import OperationGroup
                entries = onboarding.repository.list(binding.scope_ref, ENTRY_KIND, RegisteredService, limit=100)
                assets, _ = enterprise_insights.allocated_catalogue(binding, entries,
                    ownership=state.application_ownership.get(binding.scope_ref))
                instances = tuple(row.instance for row in assets if row.instance is not None)
                if not permission(principal, "control:read", binding.scope_ref):
                    instances = tuple(row.model_copy(update={"configuration": {}, "configuration_digest": None})
                                      for row in instances)
                groups = tuple(OperationGroup(group_id=group, label=label,
                    capabilities=tuple(sorted({row.capability for row in instances if row.group_id == group})),
                    instances=tuple(row for row in instances if row.group_id == group))
                    for group, label in operations.GROUPS if any(row.group_id == group for row in instances))
            return OperationsDashboard(observed_at=utc_now(), groups=groups, fleet=(),
                health=(), cost_status="unavailable", model_status="unavailable", pending_reviews=0)
        if application_ref is not None:
            if not any(application_ref in authorized_applications(principal, action) for action in actions):
                raise HTTPException(403, "An authorized registered application is required.")
        if environment is not None:
            if not any(permitted_scope(principal, action, environment) and
                       (application_ref is None or permitted_scope(principal, action, application_ref)) for action in actions):
                raise HTTPException(403, "The selected application and environment require the same operational read authority.")
        return operations.dashboard(state, principal, actions, permitted_scope, fleet_projection(principal), application_ref, environment)

    def allocated_runtime_evidence(principal, binding, permission):
        """Authorize and filter the native port before any provider request."""
        if not all(permission(principal, action, binding.scope_ref)
                   for action in ("health:read", "observability:read")):
            return ()
        provider = getattr(onboarding, "runtime_observation_provider", None)
        if provider is None:
            return ()
        values = [value for value in provider.bindings.values()
                  if (value.application_ref, value.environment, value.scope_ref) ==
                  (binding.application_ref, binding.environment, binding.scope_ref)]
        if len(values) > 8:
            raise HTTPException(503, "The approved runtime observation inventory exceeds its read bound.")
        from aigp_console_api.onboarding.observations import collect_runtime_observations

        return collect_runtime_observations(provider, values,
            application_ref=binding.application_ref, environment=binding.environment,
            scope_ref=binding.scope_ref)

    def selected_enterprise_insights(principal, application_ref=None, environment=None, *,
                                    include_native_runtime=True):
        read_action(principal, "fleet:read", "execute:read", "control:read")
        binding = allocated_workspace(principal, application_ref, environment,
                                      ("fleet:read", "execute:read", "control:read"))
        extra_assets, extra_edges, runtime_evidence = (), (), ()
        permission = permitted_scope
        consumer_evidence, consumer_status = (), "not-configured"
        if binding is not None:
            permission = allocated_permission(binding)
            operational = any(permission(principal, action, binding.scope_ref)
                              for action in ("fleet:read", "execute:read"))
            projection = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(),
                health=(), cost_status="unavailable", model_status="unavailable", pending_reviews=0)
            from aigp_console_api.onboarding.platform import ENTRY_KIND, RegisteredService
            from aigp_console_api.onboarding_contracts import ApplicationAdmission
            entries = ()
            if permission(principal, "registry:read", binding.scope_ref):
                entries = onboarding.repository.list(binding.scope_ref, ENTRY_KIND, RegisteredService, limit=100)
            admission = onboarding.repository.get(binding.scope_ref, "admission",
                binding.admission_ref, ApplicationAdmission)
            extra_assets, extra_edges = enterprise_insights.allocated_catalogue(
                binding, entries, admission, ownership=state.application_ownership.get(binding.scope_ref))
            if operational and include_native_runtime:
                runtime_evidence = allocated_runtime_evidence(principal, binding, permission)
                if not all(permission(principal, action, binding.scope_ref)
                           for action in ("health:read", "observability:read")):
                    consumer_status = "not-authorized"
                else:
                    provider = getattr(onboarding, "consumer_observation_provider", None)
                    if provider is not None:
                        from aigp_console_api.enterprise_insights_contracts import (
                            ConsumerOperationalEvidence,
                        )

                        try:
                            reply = provider.query(application_ref=binding.scope_ref,
                                environment=binding.environment, limit=250)
                            # Revalidate adapter model instances too; model_copy can bypass validators.
                            observed = ConsumerOperationalEvidence.model_validate(
                                reply.model_dump(mode="python", warnings=False) if isinstance(reply, ConsumerOperationalEvidence) else reply)
                        except Exception:
                            # Provider failures disclose neither payloads nor credential details.
                            consumer_status = "unavailable"
                        else:
                            coordinates = (binding.scope_ref, binding.application_ref,
                                           binding.environment, binding.scope_ref)
                            rows = (*observed.metrics, *observed.health)
                            if ((observed.application_ref, observed.environment) !=
                                    (binding.scope_ref, binding.environment)
                                    or len(rows) > 250
                                    or any((row.application_ref, row.canonical_application_ref,
                                            row.environment, row.authority_scope_ref) != coordinates for row in rows)):
                                raise HTTPException(503, "The consumer observation adapter returned invalid workspace evidence.")
                            stamp = utc_now()
                            if any(row.observed_at > stamp for row in rows):
                                raise HTTPException(503, "The consumer observation adapter returned an invalid observation time.")
                            def checked_row(row):
                                return row.model_copy(update={"status": "fresh" if row.expires_at > stamp else "stale"})
                            consumer_evidence = (observed.model_copy(update={
                                "metrics": tuple(checked_row(row) for row in observed.metrics),
                                "health": tuple(checked_row(row) for row in observed.health),
                            }),)
                            consumer_status = "available"
            elif not include_native_runtime:
                consumer_status = "omitted"
            else:
                consumer_status = "not-authorized"
        else:
            operational = any(
                (action in principal.actions or "*" in principal.actions)
                and (application_ref is None or permitted_scope(principal, action, application_ref))
                and (environment is None or permitted_scope(principal, action, environment))
                for action in ("fleet:read", "execute:read")
            )
            if operational:
                projection = operations_read(principal, application_ref, environment)
            else:
                if application_ref is None:
                    raise HTTPException(422, "Select an application for its Control access view.")
                authorize_scope(principal, "control:read", application_ref)
                if environment is not None:
                    authorize_scope(principal, "control:read", environment)
                if application_ref not in authorized_applications(principal, "control:read"):
                    raise HTTPException(403, "An authorized registered application is required.")
                projection = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(),
                    health=(), cost_status="unavailable", model_status="unavailable", pending_reviews=0)
        result = enterprise_insights.insights(
            state, projection, principal, permission, application_ref, environment,
            operational_read=operational,
            extra_authorized_assets=extra_assets, extra_authorized_edges=extra_edges,
            extra_runtime_observations=runtime_evidence,
        )
        return result.model_copy(update={
            "consumer_operations": consumer_evidence,
            "consumer_operation_status": consumer_status,
        })

    return SimpleNamespace(fleet_projection=fleet_projection, operations_read=operations_read,
                           selected_enterprise_insights=selected_enterprise_insights)


def operations_router(state, onboarding, access, reads) -> APIRouter:
    authorize_scope = access.authorize_scope
    authorize_selected_scope_pair = access.authorize_selected_scope_pair
    permitted_scope = access.permitted_scope
    authorize_job = access.authorize_job
    read_action = access.read_action
    allocated_workspace = access.allocated_workspace
    allocated_permission = access.allocated_permission
    operations_read, selected_enterprise_insights = reads.operations_read, reads.selected_enterprise_insights
    router = APIRouter()

    @router.get("/v1/operations/dashboard", response_model=OperationsDashboard)
    def operations_dashboard(principal: Principal, application_ref: str | None = Query(default=None), environment: str | None = Query(default=None)):
        return operations_read(principal, application_ref, environment)

    @router.get("/v1/operations/insights", response_model=EnterpriseInsights)
    def operations_insights(principal: Principal, application_ref: str | None = Query(default=None),
                            environment: str | None = Query(default=None)):
        return selected_enterprise_insights(principal, application_ref, environment)

    @router.get("/v1/operations/resources/{resource_ref:path}", response_model=ResourceDetail)
    def operation_resource(resource_ref: str, principal: Principal,
                           application_ref: str | None = Query(default=None),
                           environment: str | None = Query(default=None)):
        read_action(principal, "fleet:read", "execute:read")
        binding = allocated_workspace(principal, application_ref, environment,
                                      ("fleet:read", "execute:read"))
        if binding is not None:
            permission = allocated_permission(binding)
            if not permission(principal, "registry:read", binding.scope_ref):
                raise HTTPException(403, "Resource metadata requires Registry read in the selected workspace.")
            from aigp_console_api.onboarding.platform import ENTRY_KIND, RegisteredService
            entry = onboarding.repository.get(binding.scope_ref, ENTRY_KIND, resource_ref, RegisteredService)
            if entry is None:
                raise HTTPException(404, "Resource not found in the selected workspace.")
            assets, _ = enterprise_insights.allocated_catalogue(binding, (entry,),
                ownership=state.application_ownership.get(binding.scope_ref))
            instance = next((asset.instance for asset in assets if asset.instance is not None
                             and asset.instance.resource_ref == resource_ref), None)
            if instance is None:
                raise HTTPException(404, "Resource not found in the selected workspace.")
            if not permission(principal, "control:read", binding.scope_ref):
                instance = instance.model_copy(update={"configuration": {}, "configuration_digest": None})
            telemetry = {}
            if all(permission(principal, action, binding.scope_ref)
                   for action in ("observability:read", "evidence:query")):
                provider = getattr(onboarding, "consumer_telemetry_provider", None)
                if provider is not None:
                    telemetry = operations.resource_telemetry(instance, provider=provider,
                        query_resource_refs=tuple(ref for ref in
                            (entry.service.location_ref, entry.service.provider_binding_ref, entry.ref) if ref),
                        include_logs=permission(principal, "health:read", binding.scope_ref))
            return ResourceDetail(instance=instance, **(telemetry or {
                "telemetry_source": "onboarding:scoped-platform-catalogue",
                "telemetry_reason": "Scoped registration metadata is available. No authorized consumer trace or log feed is connected for this record.",
            }))
        result = operations_read(principal, application_ref, environment)
        return operations.resource_detail(state, result, resource_ref, principal, authorize_job, permitted_scope)

    @router.get("/v1/operations/hitl", response_model=list[HumanReviewItem])
    def human_review_inventory(principal: Principal, application_ref: str | None = Query(default=None), environment: str | None = Query(default=None)):
        action = read_action(principal, "fleet:read", "execute:read")
        binding_cache = {}
        authorize_selected_scope_pair(principal, action, application_ref, environment, binding_cache)
        def permission(selected_principal, selected_action, scope_ref):
            # Pair selection never grants standalone environment inventory or decisions.
            return permitted_scope(selected_principal, selected_action, scope_ref,
                                   binding_cache=binding_cache)
        refs = {value for value in (application_ref, environment) if value}
        return [item for item in operations.human_reviews(state, principal, action, permission)
                if not refs or item.review.scope_ref in refs]

    @router.post("/v1/operations/hitl/{review_ref}/decisions", response_model=HumanDecisionResult)
    def decide_human_review(review_ref: str, request: HumanDecisionRequest, principal: Principal,
                            idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("hitl:decide")
        review = state.reviews.get(review_ref)
        if review is None:
            raise HTTPException(404, "Human review not found.")
        authorization = authorize_scope(principal, "hitl:decide", review.scope_ref)
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        return operations.decide_human_review(state, review, request, principal.identity.subject_key, authorization, idempotency_key, principal)

    return router
