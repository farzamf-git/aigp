"""Enterprise insights do not turn allocation, intent or missing evidence into health."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api import enterprise_insights, operations
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal
from aigp_console_api.contracts import ReviewProjection, ScopeRef, utc_now
from aigp_console_api.control_configuration import configuration_key
from aigp_console_api.control_configuration_contracts import ControlConfigurationRecord
from aigp_console_api.enterprise_insights_contracts import (
    AssetCatalogueEvidence,
    EnterpriseAsset,
    EnterpriseAssetEdge,
    EnterpriseBudget,
    FinOpsEvidence,
    LedgerCostObservation,
)
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding_contracts import ApplicationWorkspaceMetadata
from aigp_console_api.operations_contracts import (
    AssetOwnership,
    CostObservation,
    InventorySnapshot,
    OperationsDashboard,
    ResourceInstance,
)
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState

APP = "application:reference"
ENV = "environment:reference"
FOREIGN = "application:foreign"


def can(principal, action, scope):
    try:
        principal.require(action, scope)
    except HTTPException:
        return False
    return True


def principal(actions=("fleet:read", "control:read"), scopes=(APP, ENV)):
    return ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN,
        subject_key="actor:operator", identity_provider="local", security_domain_id="security-domain:local"),
        actions=frozenset(actions), scope_refs=frozenset(scopes))


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    for name in ("AIGP_CONSOLE_FINOPS_FACTORY", "AIGP_CONSOLE_IDENTITY_DIRECTORY_ENABLED",
                 "AIGP_CONSOLE_IDENTITY_DIRECTORY_FACTORY", "AIGP_CONSOLE_ADOPTION_FACTORY"):
        monkeypatch.delenv(name, raising=False)
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    return state


def test_provider_inventory_ownership_does_not_confer_authority_or_runtime_health(configured):
    stamp = utc_now()
    ownership = AssetOwnership(project="AIGP", layer="platform", purpose="operational",
        source_ref="stack:reviewed", tags={"aigp:project": "AIGP"})
    row = ResourceInstance(resource_ref="resource:owned-gateway", application_ref=APP, environment=ENV,
        capability="gateway", group_id="control_plane", label="Platform API gateway",
        instance_kind="registered-resource", status="registered", status_source="aws:reviewed-platform-inventory",
        ownership=ownership, inventory=InventorySnapshot(source_ref="stack:reviewed", observed_at=stamp,
            expires_at=stamp + timedelta(days=1), infrastructure_status="ready", resource_type="AWS::ApiGatewayV2::Api"),
        configuration={"private": "owner-only"})
    configured.configured_resources[row.resource_ref] = row
    configured.configured_resources["foreign"] = row.model_copy(update={
        "resource_ref": "resource:foreign", "application_ref": FOREIGN})
    monitor = principal(actions=("fleet:read",))
    payload = result(configured, monitor)
    item = next(row for row in payload.assets.items if row.label == "Platform API gateway")
    assert item.ownership == ownership
    assert item.infrastructure_status == "ready" and item.deployment_status == "provisioned"
    assert item.observed_health == "unknown"
    assert item.instance.configuration == {} and item.instance.configuration_digest is None
    assert not any(row.binding_ref == "resource:foreign" for row in payload.assets.items)
    expired = row.inventory.model_copy(update={"observed_at": stamp-timedelta(days=2),
                                             "expires_at": stamp-timedelta(days=1)})
    configured.configured_resources[row.resource_ref] = row.model_copy(update={"inventory": expired})
    item = next(row for row in result(configured, monitor).assets.items if row.label == "Platform API gateway")
    assert item.infrastructure_status == "unavailable" and item.observed_health == "unknown"


def test_reference_assets_are_attributed_without_guessing_from_identifiers(configured):
    assert all(row.ownership.project == "AIGP" and row.ownership.purpose == "reference"
               for row in result(configured).assets.items)
    # A project name, including AIGP, is never an access rule.
    foreign = principal(scopes=(FOREIGN,))
    assert result(configured, foreign).assets.items == ()


def test_declared_requirements_and_operations_inspector_share_one_canonical_asset(configured):
    system = configured.systems["system:reference"]
    second = system.agents[0].model_copy(update={"agent_ref": "agent:second"})
    configured.systems[system.system_ref] = system.model_copy(update={"agents": (*system.agents, second)})
    catalogue = result(configured).assets
    for asset_type, binding in (("model", "inference:deterministic@1"), ("runtime", "runtime:python@1")):
        matches = [row for row in catalogue.items if row.asset_type == asset_type and row.binding_ref == binding]
        assert len(matches) == 1 and matches[0].instance is not None
        assert any(edge.target_asset_ref == matches[0].asset_ref and edge.relationship == "requires"
                   for edge in catalogue.edges)
        assert {"agent:digest", "agent:second"} <= set(matches[0].lineage_refs)


def projection(state, actor=None):
    actor = actor or principal()
    return operations.dashboard(state, actor, ("fleet:read", "execute:read"), can, (), APP, ENV)


def result(state, actor=None):
    actor = actor or principal()
    return enterprise_insights.insights(state, projection(state, actor), actor, can, APP, ENV)


def owner_configuration(state, capability, values, app=APP):
    state.control_configurations[configuration_key(app, capability)] = ControlConfigurationRecord(
        application_ref=app, capability=capability, version=1, configuration=values,
        digest="sha256:" + "a" * 64, updated_at=utc_now(), updated_by_ref="actor:administrator")


def observation(**updates):
    now = utc_now()
    return LedgerCostObservation(observation_ref="cost:1", resource_ref="resource:ledger",
        application_ref=APP, environment=ENV, kind="priced-usage", amount=Decimal("0.1"),
        currency="USD", window_start=now-timedelta(hours=1), window_end=now-timedelta(minutes=1),
        observed_at=now, expires_at=now+timedelta(minutes=5), source="ledger:native",
        ledger_ref="ledger:1", ledger_event_ref="event:1", **updates)


def attach_cost(state):
    now = utc_now()
    state.configured_resources["resource:cost"] = ResourceInstance(
        resource_ref="resource:cost", application_ref=APP, environment=ENV, capability="gateway",
        group_id="control_plane", label="Gateway", instance_kind="registered-resource", status="configured",
        status_source="adapter:inventory", configuration={"secret_reference": "secret:approved"},
        configuration_digest="sha256:" + "b" * 64,
        cost=CostObservation(amount=12, currency="USD", window_start=now-timedelta(hours=1),
            window_end=now-timedelta(minutes=1), observed_at=now, expires_at=now+timedelta(minutes=5),
            source="cost:unclassified"))


def test_missing_costs_are_unavailable_not_zero_and_allocation_is_not_admission(configured):
    payload = result(configured)
    assert payload.assets.items
    assert all(row.admission_status == "unavailable" for row in payload.assets.items)
    assert all(row.observed_health == "unknown" for row in payload.assets.items)
    assert {row.kind for row in payload.finops.categories} == set(enterprise_insights.KINDS)
    assert all(row.amount is None and row.status == "unavailable" for row in payload.finops.categories)
    assert payload.attention.items == ()


def test_catalogue_relationships_are_explicit_and_node_counts_match_returned_rows(configured):
    payload = result(configured)
    by_ref = {row.asset_ref: row for row in payload.assets.items}
    assert payload.assets.type_counts["agent"] == 1
    assert payload.assets.type_counts["contract"] >= 2
    assert sum(payload.assets.type_counts.values()) == len(payload.assets.items)
    assert payload.assets.edges
    for edge in payload.assets.edges:
        assert edge.source_asset_ref in by_ref and edge.target_asset_ref in by_ref
    assert not any(row.asset_type == "model-alias" for row in payload.assets.items)


def test_foreign_counts_edges_configurations_and_helper_context_do_not_enter_snapshot(configured):
    configured.scopes[FOREIGN] = ScopeRef(scope_type="application", safe_ref=FOREIGN,
        display_name="Foreign secret", environment=ENV, security_domain_ref="security-domain:local")
    source = configured.systems["system:reference"]
    foreign = source.model_copy(update={"application_ref": FOREIGN, "system_ref": "system:foreign"})
    configured.systems[foreign.system_ref] = foreign
    configured.configured_resources["resource:foreign"] = ResourceInstance(resource_ref="resource:foreign",
        capability="gateway", group_id="control_plane", label="Foreign gateway", application_ref=FOREIGN,
        environment=ENV, instance_kind="registered-resource", status="unknown", status_source="adopter:foreign")
    owner_configuration(configured, "routing", {"targets": [{"name": "foreign", "model_id": "secret:model"}]}, FOREIGN)
    payload = result(configured)
    assert FOREIGN not in payload.model_dump_json()
    assert "secret:model" not in payload.model_dump_json()
    assert all(row.application_ref == APP for row in payload.assets.items)


def test_fleet_read_does_not_confer_identity_routes_or_owner_configuration(configured):
    attach_cost(configured)
    owner_configuration(configured, "gateway", {"gateway_arn": "gateway:sensitive"})
    actor = principal(actions=("fleet:read",))
    payload = result(configured, actor)
    assert payload.access.status == "not-authorized"
    assert payload.access.identity is None and payload.access.grants == payload.access.routes == ()
    assert all(row.instance.configuration == {} for row in payload.assets.items if row.instance)
    assert all(row.instance.configuration_digest is None for row in payload.assets.items if row.instance)


def test_split_action_scope_grants_do_not_union_escalate_access(configured):
    actor = principal()
    actor = ConsolePrincipal(identity=actor.identity, actions=actor.actions,
        scope_refs=frozenset({APP, ENV, FOREIGN}),
        action_scope_refs={"fleet:read": frozenset({APP, ENV}), "control:read": frozenset({FOREIGN})})
    assert result(configured, actor).access.status == "not-authorized"


def test_control_only_reads_do_not_query_finops_or_expose_operational_balances(configured, monkeypatch):
    actor = principal(actions=("control:read",))
    empty = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(), health=(),
        cost_status="unavailable", model_status="unavailable", pending_reviews=0)
    monkeypatch.setenv("AIGP_CONSOLE_FINOPS_FACTORY", "do-not:load")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: pytest.fail("Control reader cannot query operational costs"))
    payload = enterprise_insights.insights(configured, empty, actor, can, APP, ENV, operational_read=False)
    assert payload.access.status == "available"
    assert payload.assets.items == payload.attention.items == payload.finops.items == ()


def test_four_identity_levels_and_configured_routes_do_not_claim_native_enforcement(configured):
    owner_configuration(configured, "gateway", {"gateway_arn": "gateway:approved"})
    owner_configuration(configured, "routing", {"enabled": True, "targets": [{
        "name": "model-default", "enabled": True, "gateway_target_ref": "target:model",
        "model_id": "model:approved", "workload_identity_ref": "identity:workload",
        "credential_provider_ref": "credential:approved", "credential_oauth_flow": "obo",
        "credential_audience": "audience:business",
    }]})
    payload = result(configured)
    assert {row.layer for row in payload.access.identity_layers} == {
        "console-human", "workload", "delegated-end-user", "downstream-provider"}
    assert any("identity:workload" in row.refs for row in payload.access.identity_layers)
    assert payload.access.routes and all(row.enforcement_status == "configured" for row in payload.access.routes)
    assert all(row.evidence_refs == () for row in payload.access.routes)
    assert "model-alias" not in payload.assets.type_counts


def test_legacy_unclassified_resource_amount_is_not_an_invoice_or_additive_sum(configured):
    attach_cost(configured)
    payload = result(configured)
    row = payload.finops.items[0]
    assert row.kind == "unclassified" and row.amount == Decimal("12")
    summary = next(row for row in payload.finops.categories if row.kind == "unclassified")
    assert summary.amount is None and summary.status == "not-additive"
    assert next(row for row in payload.finops.categories if row.kind == "billed").status == "unavailable"


class Ledger:
    def __init__(self, evidence):
        self.evidence = evidence
        self.calls = []

    def query(self, **values):
        self.calls.append(values)
        return self.evidence


def use_ledger(monkeypatch, evidence):
    ledger = Ledger(evidence)
    monkeypatch.setenv("AIGP_CONSOLE_FINOPS_FACTORY", "fixture:ledger")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: ledger)
    return ledger


def test_precise_native_ledger_events_have_separate_category_and_currency_totals(configured, monkeypatch):
    first = observation()
    second = first.model_copy(update={"observation_ref": "cost:2", "ledger_event_ref": "event:2", "amount": Decimal("0.2")})
    billed = first.model_copy(update={"observation_ref": "cost:3", "ledger_event_ref": "event:3", "kind": "billed", "amount": Decimal("0.25")})
    ledger = use_ledger(monkeypatch, FinOpsEvidence(application_ref=APP, environment=ENV,
        items=(first, second, billed), source="ledger:approved"))
    payload = result(configured)
    priced = next(row for row in payload.finops.categories if row.kind == "priced-usage")
    invoice = next(row for row in payload.finops.categories if row.kind == "billed")
    assert priced.amount == Decimal("0.3") and invoice.amount == Decimal("0.25")
    assert priced.status == invoice.status == "observed"
    assert ledger.calls == [{"application_ref": APP, "environment": ENV, "limit": 250}]
    assert payload.finops.aggregation == "separate-accounting-categories"
    assert '"amount":"0.3"' in payload.finops.model_dump_json()


@pytest.mark.parametrize("defect", ["foreign", "future", "duplicate-observation", "duplicate-event"])
def test_invalid_native_cost_evidence_fails_closed_without_leaking(configured, monkeypatch, defect):
    first = observation()
    updates = {"application_ref": FOREIGN} if defect == "foreign" else {
        "observed_at": utc_now()+timedelta(minutes=1)} if defect == "future" else {}
    first = first.model_copy(update=updates)
    rows = (first,)
    if defect.startswith("duplicate"):
        rows += (first.model_copy(update={"observation_ref": "cost:2" if defect == "duplicate-event" else first.observation_ref}),)
    use_ledger(monkeypatch, FinOpsEvidence(application_ref=APP, environment=ENV, items=rows, source="ledger:approved"))
    payload = result(configured)
    assert payload.finops.items == ()
    assert all(row.amount is None for row in payload.finops.categories)
    assert FOREIGN not in payload.model_dump_json()


def test_stale_ledger_amounts_are_retained_without_current_totals(configured, monkeypatch):
    now = utc_now()
    row = observation().model_copy(update={
        "observed_at": now-timedelta(minutes=10), "window_end": now-timedelta(minutes=11),
        "window_start": now-timedelta(hours=1), "expires_at": now-timedelta(minutes=5)})
    use_ledger(monkeypatch, FinOpsEvidence(application_ref=APP, environment=ENV, items=(row,), source="ledger:approved"))
    payload = result(configured)
    assert payload.finops.items[0].amount == Decimal("0.1")
    assert payload.finops.items[0].status == "stale"
    category = next(row for row in payload.finops.categories if row.kind == "priced-usage")
    assert category.amount is None and category.status == "stale"


def test_configured_budgets_do_not_invent_balances_or_supported_actions(configured):
    owner_configuration(configured, "finops", {"enabled": True, "currency": "USD",
        "single_request_limit": "1", "workflow_limit": "10", "daily_limit": "100", "monthly_limit": "1000"})
    payload = result(configured)
    assert payload.finops.budgets
    assert all(row.status == "configured-only" and row.reserved is None and row.usage is None
               and row.configured_action is None and row.supported_actions == () for row in payload.finops.budgets)
    assert not any(row.category == "budget" for row in payload.attention.items)


def test_observed_budget_reservations_generate_attention_without_automatic_action(configured, monkeypatch):
    now = utc_now()
    budget = EnterpriseBudget(budget_ref="budget:live", application_ref=APP, environment=ENV,
        scope="application", period="day", currency="USD", limit="10", reserved="2", usage="9",
        status="observed", source="ledger:approved", reason="Current ledger read",
        observed_at=now, expires_at=now+timedelta(minutes=5))
    use_ledger(monkeypatch, FinOpsEvidence(application_ref=APP, environment=ENV,
        budgets=(budget,), source="ledger:approved"))
    payload = result(configured)
    assert any(row.category == "budget" and row.resource_ref == "budget:live" for row in payload.attention.items)
    assert payload.finops.budgets[0].supported_actions == ()


@pytest.mark.parametrize("value", [
    {"amount": "NaN"}, {"amount": "Infinity"}, {"amount": "-0.1"},
    {"kind": "shared-infrastructure", "attribution_rule_ref": None},
    {"ledger_ref": None}, {"ledger_event_ref": None},
])
def test_bad_accounting_contracts_rejected(value):
    data = observation().model_dump(mode="json")
    with pytest.raises(ValidationError):
        LedgerCostObservation.model_validate({**data, **value})


def test_budget_contract_never_offers_an_unsupported_breach_action():
    with pytest.raises(ValidationError):
        EnterpriseBudget(budget_ref="budget:test", application_ref=APP, scope="application",
            period="day", currency="USD", limit="10", configured_action="fallback",
            status="configured-only", source="config:budget", reason="Configured intent")


def test_shared_environment_reviews_are_not_arbitrarily_attributed_to_an_application(configured):
    actor = principal(scopes=(APP, ENV, FOREIGN))
    configured.scopes[FOREIGN] = ScopeRef(scope_type="application", safe_ref=FOREIGN, display_name="Foreign",
        security_domain_ref="security-domain:local", environment=ENV)
    configured.configured_resources["resource:foreign"] = ResourceInstance(resource_ref="resource:foreign",
        application_ref=FOREIGN, environment=ENV, capability="gateway", group_id="control_plane",
        label="Other gateway", instance_kind="registered-resource", status="configured", status_source="adopter:inventory")
    configured.reviews["review:shared"] = ReviewProjection(review_ref="review:shared", scope_ref=ENV,
        state="pending", task_type="business-review", created_at=utc_now())
    view = operations.dashboard(configured, actor, "fleet:read", can, ())
    payload = enterprise_insights.insights(configured, view, actor, can)
    assert all(row.resource_ref != "review:shared" for row in payload.attention.items)


def test_bounded_catalogue_counts_and_edges_never_reference_omitted_nodes(configured, monkeypatch):
    monkeypatch.setattr(enterprise_insights, "MAX_ASSETS", 3)
    payload = result(configured)
    assert payload.assets.truncated and len(payload.assets.items) == 3
    assert sum(payload.assets.type_counts.values()) == 3
    visible = {row.asset_ref for row in payload.assets.items}
    assert all(row.source_asset_ref in visible and row.target_asset_ref in visible for row in payload.assets.edges)


def allocated_metadata():
    scope = "application-environment:registered"
    binding = SimpleNamespace(scope_ref=scope, application_ref="application:registered", environment=ENV,
        ref="binding:registered", platform_baseline_ref="baseline:platform", application_baseline_ref="baseline:application")
    entry = SimpleNamespace(scope_ref=scope, application_ref=binding.application_ref, environment=ENV,
        ref="entry:gateway", operation_ref="operation:registered", coverage="platform-catalogue-registration-only",
        service=SimpleNamespace(service_ref="service:gateway", owner="gateway", display_name="Approved shared gateway",
            provider_binding_ref=None, policy_ref="policy:approved", configuration_digest="sha256:"+"a"*64,
            provider=None, location_ref=None))
    admission = SimpleNamespace(scope_ref=scope, application_ref=binding.application_ref, environment=ENV,
        state="quarantined")
    return binding, entry, admission


def test_allocated_registration_uses_composite_authority_without_invented_health(configured):
    binding, entry, admission = allocated_metadata()
    rows, edges = enterprise_insights.allocated_catalogue(binding, (entry,), admission)
    actor = principal(scopes=(binding.scope_ref,))
    empty = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(), health=(),
        cost_status="unavailable", model_status="unavailable", pending_reviews=0)
    payload = enterprise_insights.insights(configured, empty, actor, can, binding.scope_ref, ENV,
        extra_authorized_assets=rows, extra_authorized_edges=edges)
    assert len(payload.assets.items) == 2 and len(payload.assets.edges) == 1
    assert payload.assets.type_counts == {"application": 1, "gateway": 1}
    assert all(row.admission_status == "quarantined" and row.observed_health == "unknown"
               and row.deployment_status == "unavailable" for row in payload.assets.items)
    assert all(row.authority_scope_ref == binding.scope_ref and row.canonical_application_ref == binding.application_ref
               for row in payload.assets.items)
    assert payload.access.status == "available"
    assert payload.finops.items == () and payload.attention.items == ()


def test_allocated_catalogue_publishes_safe_labels_from_exact_workspace_metadata():
    binding, entry, admission = allocated_metadata()
    binding.workspace_metadata = ApplicationWorkspaceMetadata(
        application_ref=binding.application_ref, environment=binding.environment,
        scope_ref=binding.scope_ref, display_name="Declared application",
        owner_ref="owner:team", use_case_ref="use-case:declared")
    rows, _ = enterprise_insights.allocated_catalogue(binding, (entry,), admission)
    assert rows[0].label == "Declared application"
    assert all(row.owner_ref == "owner:team" and row.use_case_ref == "use-case:declared" for row in rows)
    assert rows[1].instance.owner_ref == "owner:team"
    assert rows[1].instance.use_case == "use-case:declared"
    assert all(row.observed_health == "unknown" and row.deployment_status == "unavailable" for row in rows)
    public = str([row.model_dump() for row in rows])
    assert "organisation_ref" not in public and "source_repository_ref" not in public
    assert "data_classification_ref" not in public


@pytest.mark.parametrize("field,value", [
    ("application_ref", FOREIGN), ("environment", "environment:foreign"),
    ("scope_ref", "application-environment:foreign"),
])
def test_allocated_catalogue_repeats_safe_metadata_coordinate_validation(field, value):
    binding, entry, admission = allocated_metadata()
    metadata = ApplicationWorkspaceMetadata(application_ref=binding.application_ref,
        environment=binding.environment, scope_ref=binding.scope_ref,
        display_name="Foreign published label", owner_ref="owner:foreign", use_case_ref="use-case:foreign")
    binding.workspace_metadata = metadata.model_copy(update={field: value})
    with pytest.raises(ValueError, match="Published application metadata"):
        enterprise_insights.allocated_catalogue(binding, (entry,), admission)


def test_allocated_workspace_can_query_approved_ledger_without_inventing_runtime_presence(configured, monkeypatch):
    binding, entry, admission = allocated_metadata()
    rows, edges = enterprise_insights.allocated_catalogue(binding, (entry,), admission)
    evidence = FinOpsEvidence(application_ref=binding.scope_ref, environment=binding.environment,
        items=(observation().model_copy(update={"application_ref": binding.scope_ref}),),
        source="ledger:controlled")
    ledger = Ledger(evidence)
    monkeypatch.setenv("AIGP_CONSOLE_FINOPS_FACTORY", "fixture:ledger")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: ledger)
    actor = principal(scopes=(binding.scope_ref,))
    empty = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(), health=(),
        cost_status="unavailable", model_status="unavailable", pending_reviews=0)
    payload = enterprise_insights.insights(configured, empty, actor, can, binding.scope_ref, binding.environment,
        extra_authorized_assets=rows, extra_authorized_edges=edges)
    assert ledger.calls == [{"application_ref": binding.scope_ref, "environment": binding.environment, "limit": 250}]
    assert payload.finops.items[0].amount == Decimal("0.1")
    assert all(row.deployment_status == "unavailable" and row.observed_health == "unknown" for row in payload.assets.items)


def test_canonical_application_labels_do_not_grant_composite_catalogue_visibility(configured):
    binding, entry, admission = allocated_metadata()
    rows, edges = enterprise_insights.allocated_catalogue(binding, (entry,), admission)
    actor = principal(scopes=(binding.application_ref, ENV))
    empty = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(), health=(),
        cost_status="unavailable", model_status="unavailable", pending_reviews=0)
    payload = enterprise_insights.insights(configured, empty, actor, can, binding.scope_ref, ENV,
        extra_authorized_assets=rows, extra_authorized_edges=edges)
    assert payload.assets.items == payload.assets.edges == ()
    assert payload.access.status == "not-authorized"


@pytest.mark.parametrize("field,value", [("scope_ref", "application-environment:foreign"),
                                        ("application_ref", FOREIGN), ("environment", "environment:foreign")])
def test_allocated_catalogue_rejects_foreign_owner_records(field, value):
    binding, entry, admission = allocated_metadata()
    setattr(entry, field, value)
    with pytest.raises(ValueError, match="crosses"):
        enterprise_insights.allocated_catalogue(binding, (entry,), admission)


def registry_asset(**changes):
    return EnterpriseAsset(asset_ref="asset:tool", asset_type="tool", binding_ref="tool:search",
        label="Approved search", application_ref=APP, environment=ENV, group_id="shared",
        registration_status="registered", source="registry:owner", **changes)


def test_approved_registry_adapter_adds_real_asset_types_and_registered_edges(configured, monkeypatch):
    first = registry_asset()
    second = first.model_copy(update={"asset_ref": "asset:knowledge", "asset_type": "knowledge",
        "binding_ref": "knowledge:public", "label": "Approved knowledge"})
    edge = EnterpriseAssetEdge(edge_ref="edge:requires", source_asset_ref=first.asset_ref,
        target_asset_ref=second.asset_ref, relationship="requires", source="registry:owner")
    evidence = AssetCatalogueEvidence(application_ref=APP, environment=ENV, items=(first, second),
        edges=(edge,), source="registry:owner")
    ledger = Ledger(evidence)
    monkeypatch.setenv("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY", "fixture:registry")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: ledger)
    payload = result(configured)
    assert payload.assets.adapter_status == "available"
    assert payload.assets.type_counts["tool"] == payload.assets.type_counts["knowledge"] == 1
    assert any(row.edge_ref == edge.edge_ref for row in payload.assets.edges)
    assert ledger.calls == [{"application_ref": APP, "environment": ENV, "limit": 250}]


@pytest.mark.parametrize("defect", ["foreign-asset", "hidden-child", "changed-authority"])
def test_registry_adapters_cannot_broaden_scopes_edges_or_hidden_counts(configured, monkeypatch, defect):
    first = registry_asset()
    if defect == "foreign-asset":
        first = first.model_copy(update={"application_ref": FOREIGN})
    elif defect == "changed-authority":
        first = first.model_copy(update={"authority_scope_ref": FOREIGN})
    links = () if defect != "hidden-child" else (EnterpriseAssetEdge(edge_ref="edge:private",
        source_asset_ref=first.asset_ref, target_asset_ref="asset:hidden", relationship="contains",
        source="registry:owner"),)
    evidence = AssetCatalogueEvidence(application_ref=APP, environment=ENV, items=(first,), edges=links,
        source="registry:owner")
    monkeypatch.setenv("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY", "fixture:registry")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: Ledger(evidence))
    payload = result(configured)
    assert payload.assets.adapter_status == "unavailable"
    assert "tool" not in payload.assets.type_counts
    assert FOREIGN not in payload.model_dump_json() and "asset:hidden" not in payload.model_dump_json()


def test_registry_presence_cannot_override_platform_admission_or_missing_health(configured, monkeypatch):
    first = registry_asset(admission_status="active", observed_health="healthy")
    evidence = AssetCatalogueEvidence(application_ref=APP, environment=ENV, items=(first,), source="registry:owner")
    monkeypatch.setenv("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY", "fixture:registry")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: Ledger(evidence))
    payload = result(configured)
    tool = next(row for row in payload.assets.items if row.asset_ref == "asset:tool")
    assert tool.admission_status == "unavailable" and tool.observed_health == "unknown"


def test_risk_assessment_needs_source_and_timestamp():
    with pytest.raises(ValidationError, match="Risk assessment"):
        registry_asset(risk="high")


def test_registry_authority_label_cannot_bypass_control_environment_configuration_permission(configured, monkeypatch):
    actor = principal(actions=("fleet:read", "control:read"))
    actor = replace(actor, action_scope_refs={
        "fleet:read": frozenset({APP, ENV}), "control:read": frozenset({APP}),
    })
    instance = ResourceInstance(resource_ref="resource:adapter-private", application_ref=APP,
        environment=ENV, capability="gateway", group_id="control_plane", label="Registered gateway",
        instance_kind="registered-resource", status="configured", status_source="registry:owner",
        configuration={"credential_provider_ref": "credential:private"},
        configuration_digest="sha256:"+"a"*64)
    asset = registry_asset(authority_scope_ref=APP, instance=instance)
    evidence = AssetCatalogueEvidence(application_ref=APP, environment=ENV,
        items=(asset,), source="registry:owner")
    monkeypatch.setenv("AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY", "fixture:registry")
    monkeypatch.setattr(enterprise_insights, "load_extension", lambda _: Ledger(evidence))
    payload = result(configured, actor)
    returned = next(row for row in payload.assets.items if row.asset_ref == asset.asset_ref)
    assert returned.instance.configuration == {} and returned.instance.configuration_digest is None
    assert "credential:private" not in payload.model_dump_json()


def test_configured_finops_constraints_require_control_authority_in_selected_environment(configured):
    owner_configuration(configured, "finops", {"enabled": True, "currency": "USD", "daily_limit": 12345})
    actor = principal(actions=("fleet:read", "control:read"))
    actor = replace(actor, action_scope_refs={
        "fleet:read": frozenset({APP, ENV}), "control:read": frozenset({APP}),
    })
    payload = result(configured, actor)
    # This principal can still read universal application owner intent. It
    # cannot re-label that intent as an authorized environment constraint.
    assert all(row.environment is None for row in payload.finops.budgets)


def infrastructure(binding, **updates):
    now = utc_now()
    values = {
        "binding_ref": "runtime:test", "scope_ref": binding.scope_ref,
        "application_ref": binding.application_ref, "environment": binding.environment,
        "provider": "aws-lambda", "observed_at": now, "expires_at": now+timedelta(minutes=5),
        "infrastructure_status": "ready", "configured_version": "2",
        "expected_configuration_digest": "sha256:"+"a"*64,
        "observation_digest": "sha256:"+"c"*64,
        "source": "aws:qualified-native-read", "reason_code": "native-infrastructure-ready",
    }
    return RuntimeInfrastructureEvidence.model_validate({**values, **updates})


def infrastructure_result(state, *, actions="fleet:read,health:read,observability:read", **changes):
    binding, entry, admission = allocated_metadata()
    entry.service.provider_binding_ref = "runtime:test"
    rows, edges = enterprise_insights.allocated_catalogue(binding, (entry,), admission)
    actor = principal(actions=tuple(actions.split(",")), scopes=(binding.scope_ref,))
    empty = OperationsDashboard(observed_at=utc_now(), groups=(), fleet=(), health=(),
        cost_status="unavailable", model_status="unavailable", pending_reviews=0)
    evidence = infrastructure(binding, **changes)
    return enterprise_insights.insights(state, empty, actor, can, binding.scope_ref, binding.environment,
        extra_authorized_assets=rows, extra_authorized_edges=edges, extra_runtime_observations=(evidence,))


def test_ready_infrastructure_remains_distinct_from_running_application_or_ordinary_traffic(configured):
    payload = infrastructure_result(configured)
    gateway = next(row for row in payload.assets.items if row.asset_type == "gateway")
    assert gateway.infrastructure_status == "ready" and gateway.instance.status == "infrastructure-ready"
    assert gateway.observed_health == "unknown" and gateway.deployment_status == "unavailable"
    assert gateway.admission_status == "quarantined"
    assert payload.runtime_infrastructure[0].ordinary_traffic_verified is False
    assert payload.attention.items == ()


@pytest.mark.parametrize("actions", ["fleet:read", "fleet:read,health:read", "fleet:read,observability:read"])
def test_runtime_metrics_require_both_separate_disclosure_grants(configured, actions):
    payload = infrastructure_result(configured, actions=actions)
    assert payload.runtime_infrastructure == ()
    gateway = next(row for row in payload.assets.items if row.asset_type == "gateway")
    assert gateway.infrastructure_status == "unavailable" and gateway.observed_health == "unknown"


@pytest.mark.parametrize("status", ["not-ready", "mismatched", "unavailable"])
def test_native_infrastructure_exceptions_produce_attention_without_claiming_business_failure(configured, status):
    payload = infrastructure_result(configured, infrastructure_status=status)
    assert payload.runtime_infrastructure[0].infrastructure_status == status
    assert len(payload.attention.items) == 1
    assert payload.attention.items[0].category == "health"
    assert payload.attention.items[0].severity == ("warning" if status == "unavailable" else "critical")
    assert "Ordinary application traffic is not verified" in payload.attention.items[0].reason


def test_stale_native_infrastructure_is_not_current_readiness(configured):
    now = utc_now()
    payload = infrastructure_result(configured, observed_at=now-timedelta(minutes=10),
        expires_at=now-timedelta(minutes=5))
    assert next(row for row in payload.assets.items if row.asset_type == "gateway").infrastructure_status == "unavailable"
    assert payload.attention.items[0].category == "telemetry"
    assert payload.attention.items[0].severity == "warning"


@pytest.mark.parametrize("updates", [
    {"scope_ref": "application-environment:foreign"},
    {"application_ref": FOREIGN},
    {"environment": "environment:foreign"},
])
def test_native_infrastructure_foreign_bindings_do_not_leak_metrics_or_counts(configured, updates):
    payload = infrastructure_result(configured, **updates)
    assert payload.runtime_infrastructure == payload.attention.items == ()
    assert FOREIGN not in payload.model_dump_json()


def test_future_infrastructure_observation_is_not_trusted(configured):
    now = utc_now()
    payload = infrastructure_result(configured, observed_at=now+timedelta(minutes=1), expires_at=now+timedelta(minutes=5))
    assert payload.runtime_infrastructure == payload.attention.items == ()
    assert all(row.infrastructure_status == "unavailable" for row in payload.assets.items)


def test_wrong_configuration_digest_cannot_set_runtime_asset_readiness(configured):
    payload = infrastructure_result(configured, expected_configuration_digest="sha256:"+"f"*64)
    assert next(row for row in payload.assets.items if row.asset_type == "gateway").infrastructure_status == "unavailable"
    assert all(row.observed_health == "unknown" for row in payload.assets.items)
