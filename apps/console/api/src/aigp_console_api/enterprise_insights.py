"""Bounded enterprise views over authoritative scoped owners and read adapters."""
from __future__ import annotations

import os
from collections import Counter
from decimal import Decimal
from typing import Protocol
from urllib.parse import urlencode

from aigp_console_api import control_configuration
from aigp_console_api.contracts import utc_now
from aigp_console_api.enterprise_insights_contracts import (
    AssetCatalogueEvidence,
    AttentionItem,
    CostCategorySummary,
    EffectiveConsoleGrant,
    EnterpriseAccess,
    EnterpriseAsset,
    EnterpriseAssetCatalogue,
    EnterpriseAssetEdge,
    EnterpriseAttention,
    EnterpriseBudget,
    EnterpriseFinOps,
    EnterpriseInsights,
    FinOpsEvidence,
    GovernedRoute,
    IdentityLayer,
    LedgerCostObservation,
)
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.operations_contracts import ResourceInstance
from aigp_console_api.services import _digest
from aigp_console_api.work import load_extension

MAX_ASSETS = 500
MAX_EDGES = 1000
MAX_ATTENTION = 500
MAX_PROVIDER_WORKSPACES = 20
KINDS = ("reservation", "priced-usage", "shared-infrastructure", "billed", "unclassified")
CAPABILITY_TYPES = {
    "gateway": "gateway", "identity": "identity-provider", "contracts": "contract",
    "config": "configuration", "rag": "knowledge", "memory": "data",
    "agentcore_runtime": "runtime", "orchestration": "runtime", "durable": "runtime",
    "inference": "model",
}


def _ref(kind, *coordinates):
    return f"{kind}:" + _digest(coordinates).removeprefix("sha256:")


def _operational_pairs(projection):
    """Pairs have already passed the caller's same-action authorization."""
    return {(row.application_ref, row.environment) for group in projection.groups for row in group.instances} | {
        (row.application_ref, row.environment) for row in projection.fleet
    }


def _path(path, application_ref, environment, **selection):
    return path + "?" + urlencode({
        **selection, "application": application_ref,
        **({"environment": environment} if environment else {}),
    })


class AssetCatalogueProvider(Protocol):
    """Queries approved registry owners, never arbitrary URLs or browser imports."""
    def query(self, *, application_ref: str, environment: str, limit: int) -> AssetCatalogueEvidence: ...


def _asset_adapter_inventory(projection):
    if not os.getenv("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY"):
        return (), (), False, "not-configured"
    rows, links = [], []
    stamp = utc_now()
    workspaces = sorted(pair for pair in _operational_pairs(projection) if pair[1] is not None)
    truncated = len(workspaces) > MAX_PROVIDER_WORKSPACES
    try:
        provider = load_extension("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY")
        for app, env in workspaces[:MAX_PROVIDER_WORKSPACES]:
            value = provider.query(application_ref=app, environment=env, limit=250)
            result = AssetCatalogueEvidence.model_validate(value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
            if (result.application_ref, result.environment) != (app, env):
                raise ValueError("Registry adapter changed the authorized workspace")
            if any((row.application_ref, row.environment) != (app, env) for row in result.items):
                raise ValueError("Registry assets do not bind the exact requested workspace")
            ids = {row.asset_ref for row in result.items}
            if len(ids) != len(result.items) or any(
                edge.source_asset_ref not in ids or edge.target_asset_ref not in ids for edge in result.edges
            ):
                raise ValueError("Registry relations must join distinct authorized returned assets")
            for row in result.items:
                if row.authority_scope_ref is not None and row.authority_scope_ref != app:
                    raise ValueError("Registry assets cannot change their authority scope")
                updates = {"admission_status": "unavailable"}
                if row.instance is not None and (row.instance.application_ref, row.instance.environment) != (app, env):
                    raise ValueError("Registry instance is not in the requested workspace")
                if row.instance is None or row.instance.observed_at is None or row.instance.expires_at is None or not (
                    row.instance.observed_at <= stamp < row.instance.expires_at
                ):
                    updates["observed_health"] = "unknown"
                if row.risk_observed_at and row.risk_observed_at > stamp:
                    updates.update(risk=None, risk_source=None, risk_observed_at=None)
                rows.append(row.model_copy(update=updates))
            links.extend(result.edges)
            truncated |= result.truncated
        return tuple(rows), tuple(links), truncated, "available"
    except Exception:
        # Adapter failures cannot leak partial foreign rows or inferred counts.
        return (), (), truncated, "unavailable"


def assets(state, projection, principal, permitted, extra_authorized_assets=(), extra_authorized_edges=()):
    rows, edges = {}, {}
    pairs = _operational_pairs(projection)

    def add(asset_type, binding_ref, app, env, *, label=None, group="shared", source="console:registered-binding", **values):
        key = _ref("asset", asset_type, binding_ref, app, env)
        values.setdefault("ownership", state.application_ownership.get(app))
        candidate = EnterpriseAsset(
            asset_ref=key, asset_type=asset_type, binding_ref=binding_ref,
            label=label or binding_ref, application_ref=app, environment=env,
            group_id=group, registration_status=values.pop("registration_status", "configured"), source=source, **values,
        )
        if key not in rows:
            rows[key] = candidate
        else:
            previous = rows[key]
            # One canonical requirement may be consumed by several agents.
            # Keep each explicitly attributed consumer/source/inspector in
            # lineage; a representative inspector is not its sole consumer.
            lineage = {*previous.lineage_refs, *candidate.lineage_refs, previous.source, candidate.source}
            for instance in (previous.instance, candidate.instance):
                if instance is not None:
                    lineage.add(instance.resource_ref)
            rows[key] = previous.model_copy(update={"lineage_refs": tuple(sorted(lineage))})
        return key

    def connect(source, target, relationship, provenance, evidence=()):
        key = _ref("asset-edge", source, target, relationship, provenance)
        edges[key] = EnterpriseAssetEdge(edge_ref=key, source_asset_ref=source,
            target_asset_ref=target, relationship=relationship, source=provenance,
            evidence_refs=evidence)

    for group in projection.groups:
        for row in group.instances:
            can_control = permitted(principal, "control:read", row.application_ref) and (
                row.environment is None or permitted(principal, "control:read", row.environment)
            )
            # Operational inventory does not confer owner configuration reads.
            instance = row if can_control else row.model_copy(update={"configuration": {}, "configuration_digest": None})
            known_environments = {env for app, env in pairs if app == row.application_ref and env is not None}
            application_environment = row.environment or (
                next(iter(known_environments)) if len(known_environments) == 1 else None
            )
            app = add("application", row.application_ref, row.application_ref, application_environment,
                group="core", source="console:authorized-application-inventory")
            # These two Console owners already publish their canonical binding
            # as the label. The operations resource ref identifies an inspector,
            # not another registry asset. Reuse that binding so declared
            # requires-edges and the rich inspector attach to one catalogue row.
            binding_ref = row.label if row.instance_kind == "configured-binding" and row.status_source in {
                "enterprise-control-binding", "system-requirement-binding"} else row.resource_ref
            key = add("deployment" if row.instance_kind == "deployment" else CAPABILITY_TYPES.get(row.capability,
                "governance" if row.group_id == "governance" else "shared-service"),
                binding_ref, row.application_ref, row.environment, label=row.label, group=row.group_id,
                source=row.status_source, instance=instance, owner_ref=row.owner_ref, version=row.version,
                ownership=row.ownership,
                registration_status="registered" if row.instance_kind in {"registered-resource", "deployment"} else "configured",
                deployment_status=row.status if row.instance_kind == "deployment" else
                    "provisioned" if row.status_source == "aws:reviewed-platform-inventory" else "unavailable",
                infrastructure_status=row.inventory.infrastructure_status if row.inventory is not None
                    and row.inventory.observed_at <= utc_now() < row.inventory.expires_at else "unavailable",
                observed_health=row.status if row.observed_at is not None and row.expires_at is not None else "unknown",
                lineage_refs=row.lineage_refs)
            connect(app, key, "contains", "console:authorized-application-inventory")

    # A snapshot's declared edges/bindings establish relationships. Dotted
    # names, catalog owners and deployment tags do not establish them.
    for system in state.systems.values():
        if (system.application_ref, system.environment) not in pairs:
            continue
        app, env = system.application_ref, system.environment
        application = add("application", app, app, env, group="core")
        nodes = {}
        for boundary in system.entry_boundaries:
            nodes[boundary] = add("boundary", boundary, app, env, group="control_plane", source=system.digest)
            connect(application, nodes[boundary], "contains", system.digest)
        for agent in system.agents:
            nodes[agent.agent_ref] = add("agent", agent.agent_ref, app, env,
                group="execution", source=system.digest,
                lineage_refs=(system.system_ref, system.control_profile_ref))
            connect(application, nodes[agent.agent_ref], "contains", system.digest)
            for asset_type, requirement in (
                ("contract", agent.input_contract_ref), ("contract", agent.output_contract_ref),
                ("runtime", agent.runtime_requirement_ref), ("model", agent.inference_requirement_ref),
                ("identity-provider", agent.identity_requirement_ref),
            ):
                target = add(asset_type, requirement, app, env, source=system.digest)
                connect(nodes[agent.agent_ref], target, "requires", system.digest)
        for edge in system.edges:
            if edge.source_ref in nodes and edge.target_ref in nodes:
                connect(nodes[edge.source_ref], nodes[edge.target_ref], "calls", system.digest)
        if permitted(principal, "control:read", app) and permitted(principal, "control:read", env):
            record = state.control_configurations.get(control_configuration.configuration_key(app, "routing"))
            if record:
                for target in record.configuration.get("targets", ()):
                    # A routing target name is not a model alias.
                    if target.get("model_id"):
                        model = add("model", target["model_id"], app, env, source=record.digest)
                        connect(application, model, "requires", record.digest)
    adapter_rows, adapter_links, adapter_truncated, adapter_status = _asset_adapter_inventory(projection)
    # Allocated inputs come from the API's verified composite partition.
    # Registry adapter output cannot turn an application label into such a
    # partition merely by setting authority_scope_ref.
    scoped_rows = [(value, True) for value in extra_authorized_assets]
    scoped_rows.extend((value, False) for value in adapter_rows)
    for value, allocated_owner_record in scoped_rows:
        row = EnterpriseAsset.model_validate(value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
        scope = row.authority_scope_ref or row.application_ref
        # Allocated applications use their exact composite scope. Canonical
        # application and environment labels never manufacture permission.
        if not any(permitted(principal, action, scope) and (
            allocated_owner_record and row.authority_scope_ref is not None
            or row.environment is None or permitted(principal, action, row.environment)
        ) for action in ("fleet:read", "execute:read")):
            continue
        can_control = permitted(principal, "control:read", scope) and (
            allocated_owner_record and row.authority_scope_ref is not None
            or row.environment is None or permitted(principal, "control:read", row.environment)
        )
        if row.instance and not can_control:
            row = row.model_copy(update={"instance": row.instance.model_copy(update={"configuration": {}, "configuration_digest": None})})
        rows.setdefault(row.asset_ref, row)
    for value in (*extra_authorized_edges, *adapter_links):
        edge = EnterpriseAssetEdge.model_validate(value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
        if edge.source_asset_ref in rows and edge.target_asset_ref in rows:
            edges.setdefault(edge.edge_ref, edge)
    items = tuple(sorted(rows.values(), key=lambda row: (row.application_ref, row.environment or "", row.asset_type, row.label, row.asset_ref)))[:MAX_ASSETS]
    visible = {row.asset_ref for row in items}
    links = tuple(edge for edge in sorted(edges.values(), key=lambda row: row.edge_ref)
                  if edge.source_asset_ref in visible and edge.target_asset_ref in visible)[:MAX_EDGES]
    return EnterpriseAssetCatalogue(items=items, edges=links,
        type_counts=dict(sorted(Counter(row.asset_type for row in items).items())),
        source="console:authorized-owner-inventory",
        truncated=adapter_truncated or len(rows) > MAX_ASSETS or len(edges) > MAX_EDGES,
        adapter_status=adapter_status,
        adapter_reason="Approved scoped registry adapter returned its bounded authorized inventory."
        if adapter_status == "available" else "Approved registry adapter was unavailable or returned invalid scoped evidence."
        if adapter_status == "unavailable" else "Only the authorized Console owner inventory is connected.")


def allocated_catalogue(binding, registered_services, admission=None, registration=None, workspace_metadata=None,
                        ownership=None):
    """Project only owner records already read from an authorized partition.

    Root's API resolver supplies exact scoped records, never an unfiltered
    onboarding directory/table scan. This method repeats record binding checks.
    No service registration is presented as provider deployment or health.
    """
    if admission is not None and (
        admission.scope_ref, admission.application_ref, admission.environment
    ) != (binding.scope_ref, binding.application_ref, binding.environment):
        raise ValueError("Admission and allocated catalogue bind different workspaces")
    if registration is not None and (registration.application_ref != binding.application_ref
            or binding.environment not in registration.environment_refs):
        raise ValueError("Application metadata does not bind the allocated workspace")
    metadata = workspace_metadata or getattr(binding, "workspace_metadata", None)
    if metadata is not None and (metadata.scope_ref, metadata.application_ref, metadata.environment) != (
        binding.scope_ref, binding.application_ref, binding.environment
    ):
        raise ValueError("Published application metadata does not bind the allocated workspace")
    app = EnterpriseAsset(
        asset_ref=_ref("asset", "application", binding.application_ref, binding.scope_ref, binding.environment),
        asset_type="application", binding_ref=binding.application_ref,
        label=metadata.display_name if metadata else registration.display_name if registration else binding.application_ref,
        application_ref=binding.scope_ref, environment=binding.environment,
        authority_scope_ref=binding.scope_ref, canonical_application_ref=binding.application_ref,
        group_id="core", registration_status="registered",
        admission_status=admission.state if admission else "unavailable",
        source="onboarding:authorized-allocation-binding",
        ownership=ownership,
        owner_ref=metadata.owner_ref if metadata else registration.owner_ref if registration else None,
        use_case_ref=metadata.use_case_ref if metadata else registration.use_case_ref if registration else None,
        lineage_refs=(binding.ref, binding.platform_baseline_ref, binding.application_baseline_ref),
    )
    rows, edges = [app], []
    for entry in registered_services:
        if (entry.scope_ref, entry.application_ref, entry.environment) != (
            binding.scope_ref, binding.application_ref, binding.environment
        ):
            raise ValueError("Registered service crosses an allocated workspace boundary")
        service = entry.service
        capability = service.owner
        from aigp_console_api.operations import DOMAINS
        instance = ResourceInstance(
            resource_ref=entry.ref, capability=capability, group_id=DOMAINS[capability],
            label=service.display_name, application_ref=binding.scope_ref, environment=binding.environment,
            instance_kind="registered-resource", status="registered",
            status_source="onboarding:platform-catalogue-registration-only",
            provider=service.provider, location_ref=service.location_ref,
            owner_ref=app.owner_ref, use_case=app.use_case_ref,
            ownership=ownership,
            configuration={"service_ref": service.service_ref, "provider_binding_ref": service.provider_binding_ref,
                           "policy_ref": service.policy_ref, "coverage": entry.coverage},
            configuration_digest=service.configuration_digest,
            lineage_refs=(entry.ref, entry.operation_ref, service.policy_ref, service.configuration_digest),
        )
        row = EnterpriseAsset(
            asset_ref=_ref("asset", capability, service.service_ref, binding.scope_ref, binding.environment),
            asset_type=CAPABILITY_TYPES.get(capability, "governance" if DOMAINS[capability] == "governance" else "shared-service"),
            binding_ref=service.service_ref, label=service.display_name,
            application_ref=binding.scope_ref, environment=binding.environment,
            authority_scope_ref=binding.scope_ref, canonical_application_ref=binding.application_ref,
            provider_binding_ref=service.provider_binding_ref,
            group_id=DOMAINS[capability], registration_status="registered",
            admission_status=app.admission_status, source="onboarding:platform-catalogue-registration-only",
            instance=instance, owner_ref=app.owner_ref, use_case_ref=app.use_case_ref, lineage_refs=instance.lineage_refs,
            ownership=ownership,
        )
        rows.append(row)
        edges.append(EnterpriseAssetEdge(edge_ref=_ref("asset-edge", app.asset_ref, row.asset_ref),
            source_asset_ref=app.asset_ref, target_asset_ref=row.asset_ref, relationship="contains",
            source="onboarding:exact-scoped-platform-service-entry"))
    if len({row.asset_ref for row in rows}) != len(rows):
        raise ValueError("Allocated catalogue contains duplicated owned service references")
    return tuple(rows), tuple(edges)


def access(state, projection, principal, permitted, application_ref, environment, allocated_scopes=frozenset()):
    pairs = _operational_pairs(projection)
    if application_ref is not None and permitted(principal, "control:read", application_ref):
        pairs.add((application_ref, environment))
    allowed = {(app, env) for app, env in pairs if permitted(principal, "control:read", app)
               and (app in allocated_scopes or env is None or permitted(principal, "control:read", env))}
    if not allowed:
        return EnterpriseAccess(status="not-authorized",
            reason="Effective access and configured routes require Control read authority in the exact selected workspace.")
    grants, routes, workload, delegated, downstream = [], [], set(), set(), set()
    for app, env in sorted(allowed, key=lambda pair: (pair[0], pair[1] or "")):
        for action in sorted(principal.actions - {"*"}):
            grants.append(EffectiveConsoleGrant(action=action, application_ref=app, environment=env,
                allowed=permitted(principal, action, app) and (app in allocated_scopes or env is None or permitted(principal, action, env)),
                source="console:current-principal-authorization"))
        gateway = state.control_configurations.get(control_configuration.configuration_key(app, "gateway"))
        routing = state.control_configurations.get(control_configuration.configuration_key(app, "routing"))
        boundary = (gateway.configuration.get("gateway_arn") or gateway.configuration.get("gateway_url")) if gateway else None
        if routing:
            for target in routing.configuration.get("targets", ()):
                target_ref = target.get("gateway_target_ref") or target.get("registry_record") or target.get("model_id")
                if not target_ref:
                    continue
                routes.append(GovernedRoute(route_ref=_ref("route", app, env, routing.digest, target["name"]),
                    application_ref=app, environment=env, source_ref=boundary or "configuration:routing",
                    target_ref=target_ref, boundary_ref=boundary, configuration_digest=routing.digest,
                    enforcement_status="configured" if target.get("enabled") and routing.configuration.get("enabled") else "unavailable",
                    source="console:reviewed-owner-configuration"))
                if target.get("workload_identity_ref"):
                    workload.add(target["workload_identity_ref"])
                if target.get("credential_provider_ref"):
                    downstream.add(target["credential_provider_ref"])
                if target.get("credential_oauth_flow") == "obo":
                    delegated.add(target.get("credential_audience") or target_ref)
        for system in state.systems.values():
            if system.application_ref != app or (env is not None and system.environment != env):
                continue
            # No cross-environment system may enter an application-wide view
            # unless its environment passes the same Control action.
            if not permitted(principal, "control:read", system.environment):
                continue
            workload.update(agent.identity_requirement_ref for agent in system.agents)
            for edge in system.edges:
                routes.append(GovernedRoute(route_ref=edge.edge_ref, application_ref=app,
                    environment=system.environment, source_ref=edge.source_ref, target_ref=edge.target_ref,
                    boundary_ref=edge.source_ref if edge.source_ref in system.entry_boundaries else None,
                    authorization_action=edge.authorization_action, configuration_digest=system.digest,
                    enforcement_status="configured", source="console:registered-system-manifest"))
    # A wildcard is represented explicitly. We cannot claim to enumerate every
    # owner-defined action from an unbounded action namespace.
    if "*" in principal.actions:
        for app, env in sorted(allowed, key=lambda pair: (pair[0], pair[1] or "")):
            grants.append(EffectiveConsoleGrant(action="*", application_ref=app, environment=env,
                allowed=permitted(principal, "*", app) and (app in allocated_scopes or env is None or permitted(principal, "*", env)),
                source="console:current-principal-authorization"))
    identity = control_configuration.identity_configuration(application_ref, directory=True,
        environment_ref=environment) if application_ref and (application_ref, environment) in allowed else None
    layers = (
        IdentityLayer(layer="console-human", refs=(principal.identity.subject_key, principal.identity.identity_provider),
            status="configured", source="console:authenticated-principal",
            reason="Current signed-in Console identity; these grants do not issue workload or business approval authority."),
        IdentityLayer(layer="workload", refs=tuple(sorted(workload)), status="configured" if workload else "unavailable",
            source="console:owner-identity-requirements",
            reason="Declared workload bindings; native token exchange and downstream permission require independent provider evidence."),
        IdentityLayer(layer="delegated-end-user", refs=tuple(sorted(delegated)), status="configured" if delegated else "unavailable",
            source="console:reviewed-routing-configuration",
            reason="Only explicitly configured on-behalf-of routes; Console sign-in does not imply user delegation."),
        IdentityLayer(layer="downstream-provider", refs=tuple(sorted(downstream)), status="configured" if downstream else "unavailable",
            source="console:reviewed-routing-configuration",
            reason="Approved credential provider references; no credentials or provider secrets are returned."),
    )
    return EnterpriseAccess(status="available", identity_layers=layers, grants=tuple(grants)[:500],
        routes=tuple(routes)[:500], identity=identity,
        reason="Current Console authorization and configured route intent. No live application policy decision or observed enforcement is inferred.")


class FinOpsEvidenceProvider(Protocol):
    """An approved adapter reads exact scoped ledgers; it cannot grant access."""
    def query(self, *, application_ref: str, environment: str, limit: int) -> FinOpsEvidence: ...


def _validate_finops_evidence(value, app, env, stamp):
    result = FinOpsEvidence.model_validate(value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
    if (result.application_ref, result.environment) != (app, env):
        raise ValueError("FinOps adapter returned another authorized workspace")
    if any((row.application_ref, row.environment) != (app, env) for row in (*result.items, *result.budgets)):
        raise ValueError("FinOps rows must bind the exact requested workspace")
    if any(row.observed_at > stamp for row in result.items) or any(
        row.observed_at and row.observed_at > stamp for row in result.budgets
    ):
        raise ValueError("FinOps evidence cannot be future dated")
    if len({row.observation_ref for row in result.items}) != len(result.items) or len(
        {row.budget_ref for row in result.budgets}
    ) != len(result.budgets):
        raise ValueError("FinOps observations and budgets need unique identities")
    ledger_keys = [(row.ledger_ref, row.ledger_event_ref, row.kind) for row in result.items if row.ledger_event_ref]
    if len(set(ledger_keys)) != len(ledger_keys):
        raise ValueError("One ledger event cannot be counted twice in the same accounting category")
    return result


def finops(state, projection, principal, permitted, allocated_pairs=()):
    stamp = utc_now()
    items, budgets, reasons = [], {}, []
    # Verified allocation partitions can have no runtime observations yet.
    # Their owner ledger may still report reservations; adding an authorized
    # query coordinate does not manufacture runtime or accounting evidence.
    pairs = _operational_pairs(projection) | set(allocated_pairs)
    truncated = False
    for group in projection.groups:
        for resource in group.instances:
            cost = resource.cost
            if cost is None or resource.environment is None or cost.observed_at > stamp:
                continue
            try:
                items.append(LedgerCostObservation(observation_ref=_ref("cost-observation", resource.resource_ref, cost.model_dump(mode="json")),
                    resource_ref=resource.resource_ref, application_ref=resource.application_ref, environment=resource.environment,
                    kind="unclassified", amount=Decimal(str(cost.amount)), currency=cost.currency.upper(),
                    window_start=cost.window_start, window_end=cost.window_end, source=cost.source,
                    observed_at=cost.observed_at, expires_at=cost.expires_at,
                    status="fresh" if cost.expires_at > stamp else "stale"))
            except ValueError:
                reasons.append("A legacy cost observation did not provide supported accounting fields.")
    provider = None
    if os.getenv("AIGP_CONSOLE_FINOPS_FACTORY"):
        try:
            provider = load_extension("AIGP_CONSOLE_FINOPS_FACTORY")
        except Exception:
            reasons.append("Approved FinOps adapter is unavailable.")
    provider_pairs = sorted(pair for pair in pairs if pair[1] is not None)
    allowed_provider_pairs = set(provider_pairs[:MAX_PROVIDER_WORKSPACES])
    if provider is not None and len(provider_pairs) > MAX_PROVIDER_WORKSPACES:
        truncated = True
        reasons.append("Native ledger queries are bounded to the first authorized workspaces; select one workspace for its complete bounded query.")
    for app, env in sorted(pairs, key=lambda pair: (pair[0], pair[1] or "")):
        if provider is not None and (app, env) in allowed_provider_pairs:
            try:
                evidence = _validate_finops_evidence(provider.query(application_ref=app, environment=env, limit=250), app, env, stamp)
                items.extend(row.model_copy(update={"status": "fresh" if row.expires_at > stamp else "stale"}) for row in evidence.items)
                budgets.update({row.budget_ref: row.model_copy(update={
                    "status": "stale" if row.status != "configured-only" and row.expires_at <= stamp else row.status,
                }) for row in evidence.budgets})
                truncated |= evidence.truncated
            except Exception:
                reasons.append("Scoped ledger adapter was unavailable or returned invalid evidence; no balances were inferred.")
        # Reviewed budget configuration is not ledger evidence. Only Control
        # readers see owner intent and no unsupported breach action is offered.
        if not permitted(principal, "control:read", app) or (
            env is not None and not permitted(principal, "control:read", env)
        ):
            continue
        record = state.control_configurations.get(control_configuration.configuration_key(app, "finops"))
        if not record:
            continue
        config = record.configuration
        if not config.get("enabled"):
            continue
        limits = [("application", "request", config.get("single_request_limit"), "single_request_limit"),
                  ("workflow", "workflow", config.get("workflow_limit"), "workflow_limit"),
                  ("application", "day", config.get("daily_limit"), "daily_limit"),
                  ("application", "month", config.get("monthly_limit"), "monthly_limit")]
        limits.extend((row["scope"], row["window"], row["amount"], f"budget_limits:{index}")
                      for index, row in enumerate(config.get("budget_limits", ())))
        for scope, period, amount, origin in limits:
            if amount is None:
                continue
            key = _ref("budget", app, env, record.digest, scope, period, origin)
            try:
                budgets.setdefault(key, EnterpriseBudget(budget_ref=key, application_ref=app, environment=env,
                    scope=scope, period=period, currency=config.get("currency", "USD").upper(), limit=Decimal(str(amount)),
                    status="configured-only", source=record.digest,
                    reason=f"Reviewed {origin} budget intent. Ledger balances and supported breach actions require the approved FinOps provider."))
            except (ValueError, ArithmeticError):
                reasons.append("A reviewed budget constraint did not provide supported accounting fields.")
    # One native event can appear in several joined resources. Invalid duplicate
    # identities fail closed instead of double counting or silently choosing one.
    identities = [(row.ledger_ref, row.ledger_event_ref, row.kind) if row.ledger_event_ref else (row.observation_ref,)
                  for row in items]
    if len(set(identities)) != len(identities):
        items = []
        reasons.append("Duplicate accounting identities made the cost projection unavailable.")
    categories = []
    for kind in KINDS:
        rows = [row for row in items if row.kind == kind]
        currencies = sorted({row.currency for row in rows})
        if not rows:
            categories.append(CostCategorySummary(kind=kind, status="unavailable", observation_count=0,
                reason="No authorized observations in this accounting category. Missing evidence is not zero."))
            continue
        for currency in currencies:
            matched = [row for row in rows if row.currency == currency]
            fresh = [row for row in matched if row.status == "fresh"]
            # Even disjoint-looking windows cannot establish additivity without
            # explicit owner ledger identities. Keep individual amounts instead.
            additive = bool(fresh) and all(row.ledger_event_ref for row in fresh)
            categories.append(CostCategorySummary(kind=kind, currency=currency,
                amount=sum((row.amount for row in fresh), Decimal(0)) if additive else None,
                status="observed" if additive else "not-additive" if fresh else "stale",
                observation_count=len(matched),
                reason="Distinct fresh owner-ledger events in one category and currency; overlapping budget scopes are not added."
                if additive else "Individual amounts retained; freshness or unique ledger identities do not establish an additive total."))
    return EnterpriseFinOps(items=tuple(items)[:500], budgets=tuple(budgets.values())[:500],
        categories=tuple(categories), source="console:authorized-finops-evidence",
        reason=" ".join(dict.fromkeys(reasons)) or "Reservations, priced usage, shared infrastructure and billed costs are separate; no invoice total or provider enforcement is inferred.",
        truncated=truncated or len(items) > 500 or len(budgets) > 500)


def attention(state, projection, financial, principal, permitted):
    stamp = utc_now()
    pairs = _operational_pairs(projection)
    rows = []

    def add(resource, app, env, severity, category, reason, source, observed=None, expires=None):
        rows.append(AttentionItem(attention_ref=_ref("attention", resource, app, env, category, reason),
            resource_ref=resource, application_ref=app, environment=env, severity=severity,
            category=category, reason=reason, source=source, observed_at=observed, expires_at=expires,
            next_path=_path("/observability" if category == "telemetry" else "/dashboard",
                app, env, **({"resource": resource} if category == "telemetry" else {"dashboard": "finops" if category == "budget" else "health"}))))

    for row in projection.fleet:
        if row.health_status in {"unhealthy", "degraded", "failed"}:
            add(row.deployment_ref, row.application_ref, row.environment, "critical", "health",
                "The latest scoped health observation requires attention.", row.runtime_source or "console:deployment-health",
                row.health_observed_at, row.runtime_expires_at)
        if row.telemetry_status != "fresh":
            add(row.deployment_ref, row.application_ref, row.environment, "warning", "telemetry",
                "Runtime observation is missing or stale; registration and deployment success do not prove a running application.",
                row.runtime_source or "console:verified-deployment-inventory", row.runtime_observed_at, row.runtime_expires_at)
        elif row.runtime_status == "stopped":
            add(row.deployment_ref, row.application_ref, row.environment, "warning", "runtime",
                "The latest current runtime observation reports stopped.", row.runtime_source,
                row.runtime_observed_at, row.runtime_expires_at)
    for health in projection.health:
        possible_apps = {a for a, e in pairs if health.scope_ref in {a, e}}
        app = health.application_ref or (next(iter(possible_apps)) if len(possible_apps) == 1 else None)
        if app is None:
            continue
        env = next((e for a, e in pairs if a == app and health.scope_ref == e), None)
        if health.status in {"unhealthy", "degraded", "failed", "unknown", "stale"}:
            add(health.component_ref, app, env, "critical" if health.status in {"unhealthy", "failed"} else "warning",
                "health", "Component health is " + health.status + "; " + ", ".join(health.reason_codes or ("inspect owner evidence",)),
                "console:scoped-health-observation", health.observed_at, health.expires_at)
    # An environment-only review shared by several applications cannot be
    # silently attributed to any single application.
    app_env = {}
    for app, env in pairs:
        if env:
            app_env.setdefault(env, set()).add(app)
    for review in state.reviews.values():
        if review.state not in {"open", "pending", "escalated"}:
            continue
        app = review.scope_ref if any(a == review.scope_ref for a, _ in pairs) else (
            next(iter(app_env[review.scope_ref])) if len(app_env.get(review.scope_ref, ())) == 1 else None
        )
        if app is None:
            continue
        env = review.scope_ref if review.scope_ref in app_env else None
        if not any(permitted(principal, action, app) and permitted(principal, action, review.scope_ref)
                   for action in ("fleet:read", "execute:read")):
            continue
        overdue = review.expires_at is not None and review.expires_at <= stamp
        add(review.review_ref, app, env, "warning" if overdue or review.state == "escalated" else "info", "human-review",
            "Human review is " + ("overdue" if overdue else review.state) + ".",
            "console:authorized-human-review", review.created_at, review.expires_at)
        rows[-1] = rows[-1].model_copy(update={"next_path": _path("/hitl", app, env)})
    for budget in financial.budgets:
        if budget.status == "stale":
            add(budget.budget_ref, budget.application_ref, budget.environment, "warning", "budget",
                "Budget ledger observation is stale; enforcement and remaining funds are not inferred.",
                budget.source, budget.observed_at, budget.expires_at)
        elif budget.status == "observed" and (budget.committed_balance if budget.committed_balance is not None else budget.usage) is not None and (
            (budget.committed_balance if budget.committed_balance is not None else budget.usage) + (budget.reserved or Decimal(0)) >= budget.limit
        ):
            add(budget.budget_ref, budget.application_ref, budget.environment, "warning", "budget",
                "Observed budget commitments and outstanding reservations meet or exceed this limit.",
                budget.source, budget.observed_at, budget.expires_at)
    rank = {"critical": 0, "warning": 1, "info": 2}
    items = tuple(sorted(rows, key=lambda row: (rank[row.severity], row.application_ref, row.resource_ref)))[:MAX_ATTENTION]
    return EnterpriseAttention(items=items, counts_by_severity=dict(Counter(row.severity for row in items)),
        source="console:authorized-observation-and-review-inventory")


def _infrastructure_catalogue(catalogue, observations):
    stamp = utc_now()
    by_binding = {(row.scope_ref, row.environment, row.binding_ref): row for row in observations}
    rows = []
    for asset in catalogue.items:
        evidence = by_binding.get((asset.authority_scope_ref or asset.application_ref, asset.environment,
                                   asset.provider_binding_ref))
        if evidence is None or (evidence.scope_ref, evidence.environment) != (
            asset.authority_scope_ref or asset.application_ref, asset.environment
        ):
            rows.append(asset)
            continue
        matches_configuration = asset.instance and (
            evidence.expected_configuration_digest == asset.instance.configuration_digest
            or evidence.expected_configuration_digest in asset.lineage_refs
        )
        fresh = evidence.observed_at <= stamp < evidence.expires_at
        status = evidence.infrastructure_status if fresh and matches_configuration else "unavailable"
        instance = asset.instance
        if instance:
            instance = instance.model_copy(update={
                "status": "infrastructure-" + status,
                "status_source": evidence.source,
                "observed_at": evidence.observed_at,
                "expires_at": evidence.expires_at,
                "version": evidence.configured_version,
            })
        rows.append(asset.model_copy(update={"infrastructure_status": status, "observed_health": "unknown",
            "instance": instance, "version": evidence.configured_version if fresh else asset.version,
            "lineage_refs": (*asset.lineage_refs, evidence.observation_digest)}))
    return catalogue.model_copy(update={"items": tuple(rows)})


def _authorized_infrastructure(extra_runtime_observations, extra_authorized_assets, principal, permitted):
    approved_scopes = {(row.authority_scope_ref or row.application_ref, row.canonical_application_ref or row.application_ref,
                        row.environment) for row in extra_authorized_assets}
    stamp = utc_now()
    rows = []
    for value in extra_runtime_observations:
        evidence = RuntimeInfrastructureEvidence.model_validate(
            value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        )
        if (evidence.scope_ref, evidence.application_ref, evidence.environment) not in approved_scopes:
            continue
        if not all(permitted(principal, action, evidence.scope_ref) for action in ("health:read", "observability:read")):
            continue
        if evidence.observed_at > stamp or any(metric.observed_at > stamp for metric in evidence.metrics):
            continue
        rows.append(evidence)
    if len({(row.scope_ref, row.binding_ref) for row in rows}) != len(rows):
        return ()
    return tuple(rows)[:100]


def _infrastructure_attention(current, evidence):
    stamp = utc_now()
    rows = list(current.items)
    for item in evidence:
        stale = item.expires_at <= stamp
        if not stale and item.infrastructure_status == "ready":
            continue
        category = "telemetry" if stale else "health"
        severity = "warning" if stale or item.infrastructure_status == "unavailable" else "critical"
        reason = "Runtime infrastructure observation is stale." if stale else (
            "Runtime infrastructure is " + item.infrastructure_status + ". Ordinary application traffic is not verified."
        )
        rows.append(AttentionItem(attention_ref=_ref("attention", item.scope_ref, item.binding_ref, item.observation_digest),
            resource_ref=item.binding_ref, application_ref=item.scope_ref, environment=item.environment,
            category=category, severity=severity, reason=reason, source=item.source,
            observed_at=item.observed_at, expires_at=item.expires_at,
            next_path=_path("/dashboard", item.scope_ref, item.environment, dashboard="health")))
    rank = {"critical": 0, "warning": 1, "info": 2}
    rows.sort(key=lambda row: (rank[row.severity], row.application_ref, row.resource_ref))
    return current.model_copy(update={"items": tuple(rows[:MAX_ATTENTION]),
        "counts_by_severity": dict(Counter(row.severity for row in rows[:MAX_ATTENTION]))})


def insights(state, projection, principal, permitted, application_ref=None, environment=None, *, operational_read=True,
             extra_authorized_assets=(), extra_authorized_edges=(), extra_runtime_observations=()):
    """Caller supplies an already-authorized operational snapshot.

    Control-only reads pass an empty snapshot and cannot query operational
    adapters, cost balances, review payloads or runtime observations.
    """
    original_permitted = permitted
    permissions = {}

    def permitted(identity, action, scope):
        key = action, scope
        if key not in permissions:
            permissions[key] = original_permitted(identity, action, scope)
        return permissions[key]

    extra_authorized_assets = tuple(
        EnterpriseAsset.model_validate(row.model_dump(mode="json") if hasattr(row, "model_dump") else row)
        for row in extra_authorized_assets
    )
    extra_authorized_assets = tuple(row for row in extra_authorized_assets
        if (application_ref is None or row.application_ref == application_ref)
        and (environment is None or row.environment == environment))
    catalogue = assets(state, projection, principal, permitted, extra_authorized_assets, extra_authorized_edges)
    infrastructure = _authorized_infrastructure(extra_runtime_observations, extra_authorized_assets, principal, permitted) if operational_read else ()
    catalogue = _infrastructure_catalogue(catalogue, infrastructure)
    allocated_scopes = frozenset(row.authority_scope_ref for row in extra_authorized_assets
                                 if row.authority_scope_ref and row.application_ref == row.authority_scope_ref)
    allocated_pairs = {(row.application_ref, row.environment) for row in extra_authorized_assets
        if row.authority_scope_ref == row.application_ref and row.environment is not None
        and any(permitted(principal, action, row.application_ref) for action in ("fleet:read", "execute:read"))}
    financial = finops(state, projection, principal, permitted, allocated_pairs) if operational_read else EnterpriseFinOps(
        items=(), budgets=(), categories=tuple(CostCategorySummary(kind=kind, status="unavailable",
            observation_count=0, reason="Operational read authority is required.") for kind in KINDS),
        source="console:authorization", reason="Operational read authority is required.")
    attentions = attention(state, projection, financial, principal, permitted) if operational_read else EnterpriseAttention(
        items=(), counts_by_severity={}, source="console:authorization")
    attentions = _infrastructure_attention(attentions, infrastructure)
    return EnterpriseInsights(observed_at=utc_now(), application_ref=application_ref, environment=environment,
        assets=catalogue, access=access(state, projection, principal, permitted, application_ref, environment, allocated_scopes),
        attention=attentions, finops=financial, runtime_infrastructure=infrastructure)
