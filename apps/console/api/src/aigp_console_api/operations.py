"""Scope-filtered operational read models and explicit adopter-owned actions."""
from __future__ import annotations

import os
import re
from typing import Protocol
from uuid import uuid4

from fastapi import HTTPException

from agentic_harness.core.capabilities import CAPABILITIES
from aigp_console_api import enterprise
from aigp_console_api.contracts import IdempotencyRecord, WorkerDocument, utc_now
from aigp_console_api.observability_plane import in_reviewer_pool, require_reviewer
from aigp_console_api.operations_contracts import (
    BuildChoices,
    BuildSetup,
    BuildSetupProjection,
    HumanDecisionResult,
    HumanReviewItem,
    OperationGroup,
    OperationsDashboard,
    ResourceDetail,
    ResourceInstance,
    ResourceTelemetry,
)
from aigp_console_api.services import _digest
from aigp_console_api.work import commit_records, load_extension

GROUPS = (("core", "Platform core"), ("shared", "Shared services"),
          ("governance", "Governance"), ("control_plane", "Control plane"),
          ("execution", "Runtimes and execution"), ("delivery", "Delivery and CI/CD"))
CONTROL_CAPABILITIES = {
    "identity_profile_ref": "identity", "policy_profile_refs": "policies",
    "contract_profile_refs": "contracts", "guardrail_profile_refs": "guardrails",
    "context_profile_ref": "context", "rate_limit_profile_refs": "policies",
    "finops_profile_ref": "finops", "hitl_profile_ref": "hitl",
    "observability_profile_ref": "observability", "health_profile_ref": "health",
    "ci_profile_ref": "ci", "cd_profile_ref": "cd", "deployment_profile_ref": "deployment",
}
DOMAINS = {entry.name: entry.domain.value for entry in CAPABILITIES}


def dashboard(state, principal, action, permitted, fleet, application_ref=None, environment=None):
    """Each row carries its provenance; a binding is never a running AWS service."""
    stamp = utc_now()
    actions = (action,) if isinstance(action, str) else action
    def can_read(scope):
        return any(permitted(principal, candidate_action, scope) for candidate_action in actions)
    applications = {scope.safe_ref for scope in state.scopes.values()
                    if scope.scope_type == "application" and can_read(scope.safe_ref)
                    and (application_ref is None or scope.safe_ref == application_ref)
                    and (environment is None or scope.environment == environment)}
    def allowed(app, env):
        return app in applications and any(permitted(principal, candidate_action, app)
            and (env is None or permitted(principal, candidate_action, env)) for candidate_action in actions)
    instances = []
    for item in state.configured_resources.values():
        if allowed(item.application_ref, item.environment) and (environment is None or item.environment == environment):
            if item.capability not in DOMAINS or DOMAINS[item.capability] != item.group_id:
                continue
            updates = {}
            if item.observed_at is not None and item.observed_at > stamp:
                updates = {"status": "unknown", "status_source": "future-adopter-observation"}
            elif item.expires_at is not None and item.expires_at <= stamp:
                updates = {"status": "unknown", "status_source": "expired-adopter-observation"}
            elif item.status in {"running", "healthy", "unhealthy", "degraded", "stopped"} and (
                item.observed_at is None or item.expires_at is None):
                updates = {"status": "unknown", "status_source": "adopter-observation-missing-freshness"}
            if item.cost is not None and item.cost.observed_at > stamp:
                updates["cost"] = None
            instances.append(item.model_copy(update=updates))
    for app in sorted(applications):
        ownership = state.application_ownership.get(app)
        baseline = enterprise.governance(state, app)
        from aigp_console_api.control_configuration import configuration_key
        for field, capability in CONTROL_CAPABILITIES.items():
            values = getattr(baseline.controls, field)
            values = values if isinstance(values, tuple) else (values,) if values else ()
            for value in values:
                owner_record = state.control_configurations.get(configuration_key(app, capability))
                instances.append(ResourceInstance(
                    resource_ref="resource:" + _digest({"app": app, "field": field, "ref": value}).removeprefix("sha256:"),
                    capability=capability, group_id=DOMAINS[capability], label=value,
                    application_ref=app, instance_kind="configured-binding", status="configured",
                    status_source="enterprise-control-binding", version=value.rsplit("@", 1)[-1] if "@" in value else None,
                    ownership=ownership,
                    lineage_refs=tuple(ref for ref in (baseline.active_control_profile_ref, baseline.digest) if ref),
                    configuration={"binding_field": field, "profile_ref": value,
                        "control_profile_ref": baseline.active_control_profile_ref,
                        "control_profile_digest": baseline.active_control_profile_digest,
                        "enterprise_governance_digest": baseline.digest, "mode": baseline.controls.mode,
                        "binding_updated_at": baseline.updated_at.isoformat(), "binding_updated_by_ref": baseline.updated_by_ref,
                        "owner_configuration": owner_record.configuration if owner_record else None,
                        "owner_configuration_status": "reviewed-certification-input" if owner_record else "not-recorded"},
                    configuration_digest=owner_record.digest if owner_record else None,
                ))
        for system in state.systems.values():
            if system.application_ref != app or not allowed(app, system.environment):
                continue
            if environment is not None and system.environment != environment:
                continue
            for agent in system.agents:
                for capability, binding in (("registry", agent.registry_manifest_ref), ("prompts", agent.prompt_bundle_ref),
                                           ("inference", agent.inference_requirement_ref), ("orchestration", agent.runtime_requirement_ref)):
                    instances.append(ResourceInstance(
                        resource_ref="resource:" + _digest({"system": system.system_ref, "agent": agent.agent_ref,
                                                            "capability": capability, "ref": binding}).removeprefix("sha256:"),
                        capability=capability, group_id=DOMAINS[capability], label=binding,
                        application_ref=app, environment=system.environment, instance_kind="configured-binding",
                        status="configured", status_source="system-requirement-binding", system_ref=system.system_ref,
                        ownership=ownership,
                        version=binding.rsplit("@", 1)[-1] if "@" in binding else None,
                        model_refs=(binding,) if capability == "inference" else (),
                        runtime_refs=(agent.runtime_requirement_ref,) if capability in {"orchestration", "inference"} else (),
                        lineage_refs=(system.system_ref, system.control_profile_ref, agent.agent_ref),
                        configuration={"system_ref": system.system_ref, "system_digest": system.digest,
                            "agent_ref": agent.agent_ref, "requirement_ref": binding,
                            "input_contract_ref": agent.input_contract_ref, "output_contract_ref": agent.output_contract_ref,
                            "capability_refs": list(agent.capability_refs)},
                    ))
    visible_fleet = [item for item in fleet if item.application_ref in applications
                     and (environment is None or item.environment == environment)]
    for item in visible_fleet:
        setup = item.delivery_setup_snapshot
        instances.append(ResourceInstance(
            resource_ref=item.deployment_ref, capability="orchestration", group_id="execution",
            label=item.system_ref, application_ref=item.application_ref, environment=item.environment,
            ownership=state.application_ownership.get(item.application_ref),
            instance_kind="deployment", status=item.runtime_status,
            status_source=item.runtime_source or "verified-deployment-history-no-runtime-heartbeat",
            version=item.release_id, owner_ref=item.runtime_owner_ref or (setup.owner_ref if setup else None),
            use_case=setup.use_case if setup else None, provider=item.provider, location_ref=item.runtime_location_ref,
            deployment_ref=item.deployment_ref, system_ref=item.system_ref,
            delivery_setup_snapshot=setup,
            observed_at=item.runtime_observed_at, expires_at=item.runtime_expires_at,
            runtime_refs=item.setup_snapshot.runtime_requirements if item.setup_snapshot else (),
            lineage_refs=item.lineage_refs,
        ))
    # Operational read authority permits inventory and observations, not owner
    # configuration. Apply field permission before dashboards and detail
    # cabinets share this inventory; client-side hiding is insufficient.
    instances = [item if permitted(principal, "control:read", item.application_ref) and (
        item.environment is None or permitted(principal, "control:read", item.environment)
    ) else item.model_copy(update={"configuration": {}, "configuration_digest": None}) for item in instances]
    environments = {scope.environment for scope in state.scopes.values() if scope.safe_ref in applications}
    health = [item for item in state.health.values()
              if (item.scope_ref in applications or item.scope_ref in environments)
              and can_read(item.scope_ref)
              and (item.application_ref is None or allowed(item.application_ref, item.scope_ref))
              and (environment is None or item.scope_ref in {environment, *applications})]
    health = [item.model_copy(update={"status": "unknown", "reason_codes": (*item.reason_codes,
              "observation-future" if item.observed_at > stamp else "observation-expired")})
              if item.observed_at > stamp or item.expires_at <= stamp else item for item in health]
    costs = [item.cost for item in instances if item.cost is not None]
    grouped = tuple(OperationGroup(group_id=group, label=label,
        capabilities=tuple(entry.name for entry in CAPABILITIES if entry.domain.value == group)
        if group != "core" else ("core", "testing"),
        instances=tuple(sorted((item for item in instances if item.group_id == group), key=lambda row: (row.label, row.resource_ref))))
        for group, label in GROUPS)
    pending = sum(1 for review in state.reviews.values() if review.scope_ref in applications | environments
                  and can_read(review.scope_ref) and review.state in {"open", "pending", "escalated"})
    return OperationsDashboard(observed_at=stamp, groups=grouped, fleet=tuple(visible_fleet), health=tuple(health),
        cost_status="observed" if any(cost.expires_at > stamp for cost in costs) else "stale" if costs else "unavailable",
        model_status="configured" if any(item.model_refs for item in instances) else "unavailable", pending_reviews=pending)


class ResourceTelemetryProvider(Protocol):
    """Adopters redact raw payloads and query only the exact authorized binding."""
    def query(self, *, resource_ref: str, application_ref: str, environment: str | None, limit: int) -> ResourceTelemetry: ...


def redacted_log_message(message):
    # Defense in depth for familiar credential forms. The adapter must attest
    # redaction and own its source-specific redaction before returning text.
    message = re.sub(r"(?i)Bearer\s+[A-Za-z0-9._~-]+", "Bearer [redacted]", message)
    message = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "[redacted-aws-key]", message)
    return re.sub(r"(?i)(password|secret|access_token|refresh_token|authorization)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", message)


def resource_telemetry(instance, *, provider=None, query_resource_ref=None,
                       query_resource_refs=None, include_logs=True):
    if provider is None and not os.getenv("AIGP_CONSOLE_TELEMETRY_FACTORY"):
        return {}
    try:
        provider = provider or load_extension("AIGP_CONSOLE_TELEMETRY_FACTORY")
        requested_resource = query_resource_ref or instance.resource_ref
        if query_resource_refs is not None:
            selector = getattr(provider, "select_resource", None)
            requested_resource = selector(application_ref=instance.application_ref,
                environment=instance.environment, resource_refs=query_resource_refs) if callable(selector) else None
            if requested_resource is None:
                return {"telemetry_reason": "No persisted resource reference matches this workspace's approved consumer feed."}
            if requested_resource not in query_resource_refs:
                raise ValueError("Telemetry selection differs from the persisted resource references")
        result = provider.query(resource_ref=requested_resource, application_ref=instance.application_ref,
                                environment=instance.environment, limit=100)
        result = ResourceTelemetry.model_validate(result.model_dump(mode="json") if hasattr(result, "model_dump") else result)
        binding = (requested_resource, instance.application_ref, instance.environment)
        if (result.resource_ref, result.application_ref, result.environment) != binding:
            raise ValueError("Telemetry adapter returned another resource or scope")
        if any((row.resource_ref, row.application_ref, row.environment) != binding for row in (*result.spans, *result.logs)):
            raise ValueError("Telemetry entries do not bind the authorized resource")
        stamp = utc_now()
        if result.observed_at > stamp or any(row.observed_at > stamp for row in result.logs) or any(
            row.started_at > stamp or (row.ended_at is not None and row.ended_at > stamp) for row in result.spans):
            raise ValueError("Telemetry observations must not be future-dated")
        if (result.spans and result.trace_status != "available") or (result.logs and result.log_status != "available"):
            raise ValueError("Telemetry availability contradicts returned records")
        def display_binding(row):
            if requested_resource == instance.resource_ref:
                return {}
            return {"resource_ref": instance.resource_ref,
                    "evidence_refs": tuple(dict.fromkeys((*row.evidence_refs, requested_resource)))}
        spans = tuple(row.model_copy(update=display_binding(row)) for row in result.spans)
        logs = tuple(row.model_copy(update={**display_binding(row), "message": redacted_log_message(row.message)})
                     for row in result.logs) if include_logs else ()
        return {"spans": spans, "logs": logs, "telemetry_source": result.source,
                "telemetry_resource_ref": requested_resource,
                "telemetry_observed_at": result.observed_at, "trace_status": result.trace_status,
                "log_status": result.log_status if include_logs else "unavailable",
                "telemetry_reason": result.reason if include_logs else
                    result.reason + " Health log summaries require Health read in this workspace."}
    except Exception:
        return {"telemetry_reason": "Configured telemetry adapter was unavailable or returned invalid scope bindings; persisted Console evidence remains available."}


def resource_detail(state, result, resource_ref, principal, authorize_job, permitted):
    instance = next((item for group in result.groups for item in group.instances if item.resource_ref == resource_ref), None)
    if instance is None:
        raise HTTPException(404, "Resource not found in authorized inventory.")
    review = state.deployment_reviews.get(instance.deployment_ref) if instance.deployment_ref else None
    journeys = {review.journey_ref} if review else set()
    jobs = []
    for job in state.jobs.values():
        if job.journey_ref not in journeys:
            continue
        try:
            authorize_job(principal, job)
            authorize_job(principal, job, "evidence:query")
        except HTTPException as error:
            if error.status_code != 403:
                raise
        else:
            jobs.append(job)
    allowed_journeys = {job.journey_ref for job in jobs}
    events = tuple(event for job in jobs for event in state.job_events.get(job.job_ref, []))
    evidence = tuple(item for item in state.evidence.values() if item.journey_ref in allowed_journeys)
    controls = tuple(item for item in state.control_events.values()
                     if item.scope_ref == instance.application_ref and item.profile_ref in instance.lineage_refs)
    # Operational read does not confer Control event visibility.
    if not permitted(principal, "control:read", instance.application_ref):
        controls = ()
    telemetry = resource_telemetry(instance) if permitted(principal, "evidence:query", instance.application_ref) and (instance.environment is None or permitted(principal, "evidence:query", instance.environment)) else {}
    return ResourceDetail(instance=instance, events=events, control_events=controls, evidence=evidence, **telemetry)


def human_reviews(state, principal, action, permitted):
    resolver_available = bool(os.getenv("AIGP_CONSOLE_HITL_RESOLVER"))
    stamp = utc_now()
    result = []
    for review in state.reviews.values():
        if not permitted(principal, action, review.scope_ref):
            continue
        expired = review.expires_at is not None and review.expires_at <= stamp
        can_decide = resolver_available and not expired and review.created_at <= stamp and review.state in {"open", "pending", "escalated"}
        if can_decide:
            can_decide = permitted(principal, "hitl:decide", review.scope_ref) and in_reviewer_pool(principal, review.scope_ref)
        result.append(HumanReviewItem(review=review, digest=_digest(review.model_dump(mode="json")),
            expired=expired, escalation=review.state == "escalated", can_decide=can_decide,
            resolution_status="available" if resolver_available else "unavailable",
            lineage_refs=tuple(value for value in (review.review_ref, review.payload_ref) if value)))
    return sorted(result, key=lambda item: item.review.created_at)


def decide_human_review(state, review, request, actor, authorization, key, principal):
    digest = _digest({"review_ref": review.review_ref, "request": request.model_dump(mode="json"), "actor": actor})
    existing = state.idempotency.get(key)
    if existing:
        if existing.operation != "hitl.decide" or existing.request_digest != digest:
            raise HTTPException(409, "Idempotency key belongs to another request.")
        return HumanDecisionResult.model_validate(state.worker_documents[existing.result_ref].attributes)
    if _digest(review.model_dump(mode="json")) != request.expected_digest:
        raise HTTPException(409, "Human review changed. Reload before deciding.")
    if review.state not in {"open", "pending", "escalated"} or review.created_at > utc_now() or (review.expires_at and review.expires_at <= utc_now()):
        raise HTTPException(409, "Human review is no longer pending or has expired.")
    if not os.getenv("AIGP_CONSOLE_HITL_RESOLVER"):
        raise HTTPException(503, "An adopter-owned human review resolution adapter is required.")
    # Race fix L2: the decider must be in this use case's reviewer pool, not only in its scope.
    require_reviewer(principal, review.scope_ref)
    # Adapter owns the actual workflow decision and must fence its own repository
    # with expected_digest/idempotency_key. Console never treats projection writes
    # as proof that an external task resumed.
    resolver = load_extension("AIGP_CONSOLE_HITL_RESOLVER")
    updated = resolver.resolve(review=review, decision=request.decision, reason=request.reason,
        actor_ref=actor, authorization_decision_ref=authorization,
        expected_digest=request.expected_digest, idempotency_key=key)
    updated = type(review).model_validate(updated.model_dump(mode="json") if hasattr(updated, "model_dump") else updated)
    expected_state = "escalated" if request.decision == "escalate" else "approved" if request.decision == "approve" else "rejected"
    immutable_fields = ("review_ref", "scope_ref", "task_type", "created_at", "payload_ref")
    if any(getattr(updated, field) != getattr(review, field) for field in immutable_fields) or updated.state != expected_state:
        raise HTTPException(502, "Adopter returned a decision for another review or scope.")
    persisted = state.reviews.get(review.review_ref)
    if persisted is None or persisted != updated:
        raise HTTPException(502, "Adopter decision was not observed in its review repository.")
    stamp = utc_now()
    ref = f"hitl-decision:{uuid4()}"
    result = HumanDecisionResult(decision_ref=ref, review_ref=review.review_ref, decision=request.decision,
        reason=request.reason, state="escalated" if request.decision == "escalate" else "resolved", actor_ref=actor,
        authorization_decision_ref=authorization, observed_at=stamp, lineage_refs=(review.review_ref, ref))
    # Review projections are adopter-owned; only the scoped decision audit is
    # written by Console. Subsequent reads observe the adapter's repository.
    commit_records(state, (("worker_documents", ref, WorkerDocument(document_ref=ref, attributes=result.model_dump(mode="json")), None),
        ("idempotency", key, IdempotencyRecord(idempotency_key=key, operation="hitl.decide", request_digest=digest,
                                             result_ref=ref, created_at=stamp), None)))
    return result


def build_projection(state, system):
    from aigp_console_api.control_configuration import configuration_digest, configuration_records
    baseline = enterprise.governance(state, system.application_ref)
    choices = state.configured_build_choices.get(system.application_ref)
    if choices is None:
        choices = BuildChoices(runtime_refs=system.runtime_requirements,
            sdk_refs=("sdk:aigp-python@0.2.1",), identity_refs=tuple(dict.fromkeys(agent.identity_requirement_ref for agent in system.agents)),
            budget_profile_refs=(baseline.controls.finops_profile_ref,) if baseline.controls.finops_profile_ref else (),
            gate_refs=(baseline.controls.ci_profile_ref,) if baseline.controls.ci_profile_ref else (),
            evaluation_profile_refs=system.evaluation_profile_refs)
    return BuildSetupProjection(setup=state.build_setups.get(system.system_ref), selected_system_digest=system.digest,
        choices=choices, inherited_controls=baseline,
        mandatory_gate_refs=(baseline.controls.ci_profile_ref,) if baseline.controls.ci_profile_ref else (),
        mandatory_evaluation_profile_refs=baseline.controls.evaluation_profile_refs,  # Control's set, not the Builder's
        owner_configuration_digest=configuration_digest(state, system.application_ref),
        reviewed_owner_configurations={record.capability: record for record in configuration_records(state, system.application_ref)},
        inherited_gateway_refs=tuple(item.resource_ref for item in state.configured_resources.values()
            if item.application_ref == system.application_ref and item.capability == "gateway"
            and item.environment in {None, system.environment}),
        configuration_status="registered" if system.application_ref in state.configured_build_choices else "not-configured")


def validate_setup_choices(projection, request):
    for field, choices in (("runtime_ref", "runtime_refs"), ("sdk_ref", "sdk_refs"),
                          ("orchestration_ref", "orchestration_refs"), ("identity_ref", "identity_refs"),
                          ("budget_profile_ref", "budget_profile_refs")):
        value = getattr(request, field)
        if value is not None and value not in getattr(projection.choices, choices):
            raise HTTPException(422, f"Select a registered {field} choice.")
    for field, choices, required in (("required_gate_refs", "gate_refs", projection.mandatory_gate_refs),
                                     ("evaluation_profile_refs", "evaluation_profile_refs", projection.mandatory_evaluation_profile_refs)):
        actual = set(getattr(request, field))
        if not set(required).issubset(actual) or not actual.issubset(getattr(projection.choices, choices)):
            raise HTTPException(422, f"{field} must retain enterprise requirements and use registered choices.")
    if projection.inherited_controls.controls.finops_profile_ref and request.budget_profile_ref != projection.inherited_controls.controls.finops_profile_ref:
        raise HTTPException(422, "Build cannot replace the inherited budget profile.")


def save_build_setup(state, system, request, actor):
    projection = build_projection(state, system)
    current = projection.setup
    if (current.version if current else 0) != request.expected_version:
        raise HTTPException(409, "Build setup changed. Reload before applying.")
    validate_setup_choices(projection, request)
    if any(job.kind == "ci" and job.scope_ref in {system.system_ref, system.application_ref}
           and job.state in {"queued", "running"} for job in state.jobs.values()):
        raise HTTPException(409, "Wait for in-flight certification before editing Build setup.")
    values = request.model_dump(mode="json", exclude={"expected_version"})
    digest = _digest({"system_ref": system.system_ref, "application_ref": system.application_ref, **values})
    setup = BuildSetup(**values, system_ref=system.system_ref, application_ref=system.application_ref,
        version=current.version + 1 if current else 1, digest=digest, updated_at=utc_now(), updated_by_ref=actor)
    commit_records(state, (("build_setups", system.system_ref, setup, current.version if current else None),))
    return build_projection(state, system)


def ci_setup_detail(state, system):
    from aigp_console_api.control_configuration import certification_configuration
    owner_configuration = certification_configuration(state, system.application_ref)
    setup = state.build_setups.get(system.system_ref)
    if setup is None:
        if system.application_ref in state.configured_build_choices:
            raise HTTPException(409, "Apply registered Build setup before submitting certification.")
        return owner_configuration
    # Revalidate choices and inherited requirements at the actual submission.
    projection = build_projection(state, system)
    validate_setup_choices(projection, setup)
    if not set(projection.mandatory_gate_refs).issubset(setup.required_gate_refs) or not set(projection.mandatory_evaluation_profile_refs).issubset(setup.evaluation_profile_refs):
        raise HTTPException(409, "Build setup no longer satisfies inherited CI requirements. Reapply setup.")
    if setup.runtime_ref not in system.runtime_requirements or setup.identity_ref not in {agent.identity_requirement_ref for agent in system.agents}:
        raise HTTPException(409, "Composition must bind the selected runtime and workload identity before certification.")
    if not set(setup.evaluation_profile_refs).issubset(system.evaluation_profile_refs):
        raise HTTPException(409, "Composition must include every selected evaluation before certification.")
    return {"build_setup_digest": setup.digest, "build_setup": setup.model_dump(mode="json"), **owner_configuration}
