"""Assistant proposal route."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from aigp_console_api import (
    assistant,
    control_configuration,
    operations,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.operations_contracts import (
    AssistantProposal,
    AssistantRequest,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def assistant_router(app, state, onboarding, access, reads, views) -> APIRouter:
    authorize_scope = access.authorize_scope
    permitted_scope = access.permitted_scope
    authorize_job = access.authorize_job
    read_action = access.read_action
    authorized_applications = access.authorized_applications
    allocated_workspace = access.allocated_workspace
    allocated_permission = access.allocated_permission
    operations_read, selected_enterprise_insights = reads.operations_read, reads.selected_enterprise_insights
    execute_nominations, list_deployment_reviews = views.execute_nominations, views.list_deployment_reviews
    published_releases = views.published_releases
    router = APIRouter()

    @router.post("/v1/assistant/proposals", response_model=AssistantProposal)
    def assistant_proposal(request: AssistantRequest, principal: Principal):
        choices = {"control": ("control:read",), "build": ("build:read",), "execute": ("execute:read",),
                   "releases": ("releases:read", "fleet:read", "build:read"),
                   "onboarding": ("onboarding:read",), "temporal": ("temporal:read",)}
        if request.section == "control" and request.control_mode == "enterprise":
            choices["control"] = ("governance:read",)
        alternatives = choices.get(request.section, ("fleet:read", "execute:read", "build:read", "control:read"))
        read_action(principal, *alternatives)
        selected_binding = None
        if request.section in {"onboarding", "temporal"}:
            if request.environment is None or not request.environment.startswith("environment:"):
                raise HTTPException(422, "Select an exact canonical application environment.")
            action = alternatives[0]
            if request.section == "onboarding":
                selected_binding = onboarding.resolve_scope(
                    request.application_ref, request.environment, principal, action=action)
            else:
                app.state.temporal_service.authorize(
                    principal, request.application_ref, request.environment, action)
        else:
            action = next((candidate_action for candidate_action in alternatives
                           if permitted_scope(principal, candidate_action, request.application_ref)
                           and (request.environment is None or permitted_scope(principal, candidate_action, request.environment))), None)
            if request.application_ref not in state.scopes and request.environment is not None:
                selected_binding = allocated_workspace(
                    principal, request.application_ref, request.environment, alternatives)
                if selected_binding is not None:
                    action = next((candidate_action for candidate_action in alternatives
                                   if allocated_permission(selected_binding)(principal, candidate_action, selected_binding.scope_ref)), None)
        if action is None:
            raise HTTPException(403, "The assistant requires one section read authority in the selected application and environment.")
        if (selected_binding is None and request.section not in {"onboarding", "temporal"}
                and request.application_ref not in authorized_applications(principal, action)):
            raise HTTPException(403, "An authorized registered application is required.")
        if selected_binding is None and request.environment is not None and request.section not in {"onboarding", "temporal"}:
            authorize_scope(principal, action, request.environment)
        required_action = {"control": "control:draft", "build": "build:edit"}.get(request.section)
        if request.section == "control" and request.control_mode == "enterprise":
            required_action = "governance:manage"
        can_apply = bool(required_action and permitted_scope(principal, required_action, request.application_ref))
        if selected_binding is not None:
            can_apply = False
            required_action = None
        if request.control_capability and request.section != "control":
            raise HTTPException(422, "Owner configuration assistance is only available in Control.")
        read_context = {}
        if selected_binding is not None and request.section not in {"onboarding", "temporal"}:
            read_context["allocation_only"] = True
            # Fleet authority does not confer onboarding, source, registry or
            # Control configuration disclosure to an assistant provider.
            read_context["workspace"] = (
                selected_binding.workspace_metadata.model_dump(mode="json")
                if selected_binding.workspace_metadata else {
                    "application_ref": selected_binding.application_ref,
                    "environment": selected_binding.environment,
                    "scope_ref": selected_binding.scope_ref,
                }
            )
            read_context["mutation_available"] = False
        if request.section == "onboarding":
            from aigp_console_api.onboarding.contract_models import SchemaDescriptor

            summary = onboarding.summary(selected_binding)
            read_context["onboarding"] = {
                key: value.model_dump(mode="json") if hasattr(value, "model_dump") else value
                for key, value in summary.items() if key != "conditions"
            }
            read_context["onboarding"]["conditions"] = [
                value.model_dump(mode="json") for value in summary["conditions"]
            ]
            try:
                principal.require("contracts:read", selected_binding.scope_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
            else:
                schemas = onboarding.repository.list(
                    selected_binding.scope_ref, "schema_inventory", SchemaDescriptor, limit=30)
                read_context["approved_schema_inventory"] = [value.model_dump(mode="json") for value in schemas]
            read_context["mutation_available"] = False
        if request.section == "temporal":
            temporal_service = app.state.temporal_service
            rows, next_cursor = temporal_service.inventory.list(
                request.application_ref, request.environment, "service", limit=20)
            read_context["temporal_services"] = [
                temporal_service.service_view(
                    principal, request.application_ref, request.environment,
                    row["service_binding_ref"]).model_dump(mode="json") for row in rows
            ]
            read_context["truncated"] = next_cursor is not None
            read_context["mutation_available"] = False
        if request.section == "control" and request.application_ref in state.scopes and permitted_scope(principal, "control:read", request.application_ref):
            read_context["identity_directory"] = control_configuration.identity_configuration(request.application_ref, directory=True,
                environment_ref=state.scopes[request.application_ref].environment).model_dump(mode="json")
        if request.section in {"welcome", "dashboard", "health", "finops", "models", "traces", "hitl", "releases", "execute"}:
            if action in {"fleet:read", "execute:read"} and selected_binding is None:
                projection = operations_read(principal, request.application_ref, request.environment)
                read_context = {
                    "fleet": [{key: item.model_dump(mode="json")[key] for key in (
                        "deployment_ref", "system_ref", "release_id", "source_revision", "runtime_status", "telemetry_status",
                        "health_status", "runtime_owner_ref", "runtime_observed_at", "runtime_expires_at", "lineage_refs")}
                        for item in projection.fleet[:20]],
                    "health": [item.model_dump(mode="json") for item in projection.health[:20]],
                    "cost_status": projection.cost_status, "model_status": projection.model_status,
                    "pending_reviews": projection.pending_reviews,
                    "native_trace_status": "unavailable", "native_log_status": "unavailable",
                    "resources": [{"resource_ref": item.resource_ref, "capability": item.capability,
                        "instance_kind": item.instance_kind, "status": item.status, "status_source": item.status_source,
                        "model_refs": item.model_refs, "cost": item.cost.model_dump(mode="json") if item.cost else None}
                        for group in projection.groups for item in group.instances][:30],
                    "truncated": len(projection.fleet) > 20 or len(projection.health) > 20
                        or sum(len(group.instances) for group in projection.groups) > 30,
                }
                if request.section == "hitl":
                    read_context["human_reviews"] = [item.model_dump(mode="json") for item in operations.human_reviews(
                        state, principal, action, permitted_scope) if item.review.scope_ref in {request.application_ref, request.environment}][:20]
                if request.section == "traces":
                    evidence_rows = []
                    for item in projection.fleet[:10]:
                        detail = operations.resource_detail(state, projection, item.deployment_ref, principal, authorize_job, permitted_scope)
                        evidence_rows.extend({"evidence_ref": evidence.evidence_ref, "journey_ref": evidence.journey_ref,
                            "category": evidence.category, "outcome": evidence.outcome, "producer": evidence.producer,
                            "observed_at": evidence.observed_at.isoformat()} for evidence in detail.evidence)
                    read_context["persisted_evidence"] = evidence_rows[:30]
            if request.section in {"dashboard", "health", "finops", "traces"}:
                # Helper inference has its own bounded native request. Its
                # context uses persisted owner records, without stacking an
                # operational polling deadline onto model inference latency.
                insight = selected_enterprise_insights(principal, request.application_ref,
                    request.environment, include_native_runtime=False)
                read_context["enterprise_insights"] = {
                    "assets": [{key: row.model_dump(mode="json")[key] for key in (
                        "asset_ref", "asset_type", "label", "application_ref", "environment",
                        "registration_status", "admission_status", "deployment_status", "observed_health",
                        "source", "lineage_refs")} for row in insight.assets.items[:30]],
                    "relationships": [row.model_dump(mode="json") for row in insight.assets.edges[:50]],
                    "access": insight.access.model_dump(mode="json", exclude={"identity"}),
                    "attention": [row.model_dump(mode="json") for row in insight.attention.items[:20]],
                    "cost_categories": [row.model_dump(mode="json") for row in insight.finops.categories],
                    "truncated": insight.assets.truncated or len(insight.assets.items) > 30
                        or len(insight.assets.edges) > 50 or len(insight.attention.items) > 20,
                }
            if request.section == "execute":
                read_context["nominations"] = [item.model_dump(mode="json") for item in execute_nominations(principal)
                    if item.application_ref == request.application_ref and (request.environment is None or item.environment == request.environment)][:20]
                read_context["deployment_reviews"] = [{key: item.model_dump(mode="json")[key] for key in (
                    "review_ref", "candidate_ref", "target_ref", "state", "plan_digest", "updated_at", "failure", "evidence_refs")}
                    for item in list_deployment_reviews(principal) if item.application_ref == request.application_ref
                    and (request.environment is None or item.environment == request.environment)][:20]
            if request.section == "releases" and action in {"releases:read", "build:read"}:
                read_context["published_sdk_releases"] = [item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                                                          for item in published_releases(principal)]
        return assistant.propose(state, request, can_apply=can_apply, required_action=required_action, read_context=read_context)

    return router
