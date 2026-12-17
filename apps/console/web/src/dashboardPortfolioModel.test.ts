import { describe, expect, it } from "vitest";
import type { EnterpriseInsights, FleetDeployment, OperationsDashboard, ResourceInstance, ScopeRef } from "./api";
import {
  checkWorkspaceInsights, checkWorkspaceOperations, dashboardSelection, dashboardSelectionSearch,
  dashboardWorkspaceAllowed, dashboardWorkspaces, resourceViewKey, selectedDashboardWorkspaces,
  bookmarkedDashboardWorkspace, bookmarkedResourceInstances,
  type DashboardWorkspace,
} from "./dashboardPortfolioModel";
import type { PortfolioPrincipal } from "./useCaseModel";

const application = "application:one", environment = "environment:prod", authority = "scope:one-prod";
function principal(changes: Partial<PortfolioPrincipal> = {}): PortfolioPrincipal {
  return {
    subject: "actor:reader", actions: ["fleet:read"], scope_refs: ["*"], action_scope_refs: null,
    console_roles: ["observer"], visible_sections: ["overview", "fleet"], hardening_profile: "demo", ...changes,
  };
}
function scope(safeRef = authority, app = application, env = environment): ScopeRef {
  return {
    safe_ref: safeRef, application_ref: app, environment_ref: env, scope_type: "application",
    display_name: "Application", parent_ref: null, environment: env, security_domain_ref: "domain:one",
  };
}
function workspace(changes: Partial<DashboardWorkspace> = {}): DashboardWorkspace {
  return {
    safeRef: authority, applicationRef: application, authorityApplicationRef: authority,
    environmentRef: environment, securityDomainRef: "domain:one", label: "Application",
    environmentLabel: "Production", deployments: [], canObserve: false,
    inventoryJoinStatus: "resolved", ...changes,
  };
}
function instance(changes: Partial<ResourceInstance> = {}): ResourceInstance {
  return {
    resource_ref: "entry:gateway", application_ref: authority, environment,
    capability: "gateway", label: "Gateway", group_id: "shared", configuration: {},
    configuration_digest: null, instance_kind: "registered-resource", status: "registered",
    status_source: "registry:approved", ...changes,
  } as ResourceInstance;
}
function insights(): EnterpriseInsights {
  return {
    schema_version: "aigp.enterprise-insights.v1", application_ref: authority, environment,
    assets: { items: [] }, finops: { items: [], budgets: [] }, runtime_infrastructure: [],
    access: { grants: [], routes: [] }, attention: { items: [] },
  } as unknown as EnterpriseInsights;
}
function operations(): OperationsDashboard {
  return { groups: [], fleet: [], health: [] } as unknown as OperationsDashboard;
}
function deployment(changes: Partial<FleetDeployment> = {}): FleetDeployment {
  return {
    application_ref: application, environment, deployment_ref: "deployment:controlled",
    system_ref: "system:controlled", release_id: "release:controlled", target_ref: "target:controlled",
    candidate_ref: "candidate:controlled", review_ref: "review:controlled",
    source_revision: "source:controlled", control_profile_ref: "control:controlled",
    control_profile_digest: "sha256:" + "a".repeat(64), system_digest: "sha256:" + "b".repeat(64),
    deployed_by_ref: "actor:operator", provider: "provider:controlled",
    deployment_status: "current", runtime_status: "unknown", telemetry_status: "unknown",
    health_status: "unknown", health_observed_at: null, freshness_seconds: null,
    evidence_refs: [], lineage_refs: [], agent_refs: [], runtime_agent_refs: [], runtime_evidence_refs: [],
    runtime_observation_ref: null, runtime_location_ref: null, runtime_owner_ref: null,
    runtime_source: null, runtime_observed_at: null, runtime_expires_at: null,
    delivery_setup_snapshot: null, setup_snapshot: null, marketplace_lineage_snapshot: {}, verified_at: "2026-10-22T00:00:00Z",
    ...changes,
  };
}

describe("dashboard portfolio URL selection", () => {
  const workspaces = [workspace(), workspace({ safeRef: "scope:two-prod", authorityApplicationRef: "scope:two-prod",
    applicationRef: "application:two", label: "Application two" })];

  it("defaults to every currently authorized descriptor without a first-workspace fallback", () => {
    for (const search of ["", "?dashboard=health", "?portfolio=all&workspace=scope%3Aone-prod",
      "?portfolio=unexpected&workspace=scope%3Aone-prod"]) {
      const selection = dashboardSelection(search);
      expect(selection).toEqual({ mode: "all", refs: [] });
      expect(selectedDashboardWorkspaces(workspaces, selection)).toEqual(workspaces);
    }
    expect(selectedDashboardWorkspaces([], dashboardSelection(""))).toEqual([]);
  });

  it("retains an explicit subset and ignores remembered references outside authorized descriptors", () => {
    const selection = dashboardSelection("?portfolio=selected&workspace=scope%3Atwo-prod&workspace=scope%3Aforeign"
      + "&workspace=scope%3Atwo-prod");
    expect(selection).toEqual({ mode: "selected", refs: ["scope:two-prod", "scope:foreign"] });
    expect(selectedDashboardWorkspaces(workspaces, selection)).toEqual([workspaces[1]]);
    expect(selectedDashboardWorkspaces(workspaces, dashboardSelection("?portfolio=selected&workspace=scope%3Aforeign"))).toEqual([]);
  });

  it("preserves an explicitly empty selection through serialization and reopening", () => {
    const search = dashboardSelectionSearch("?dashboard=assets", { mode: "selected", refs: [] });
    expect(dashboardSelection(search)).toEqual({ mode: "selected", refs: [] });
    expect(selectedDashboardWorkspaces(workspaces, dashboardSelection(search))).toEqual([]);
    expect(new URLSearchParams(search).get("dashboard")).toBe("assets");
  });

  it("switches selection without retaining a resource cabinet from the previous owner", () => {
    const initial = "?dashboard=assets&filter=gateway&portfolio=selected&workspace=scope%3Aold"
      + "&resource=entry%3Agateway&resource_workspace=scope%3Aold&asset=asset%3Aone&asset_workspace=scope%3Aold";
    const selected = new URLSearchParams(dashboardSelectionSearch(initial, {
      mode: "selected", refs: ["scope:two-prod", authority, authority],
    }));
    expect(selected.get("dashboard")).toBe("assets");
    expect(selected.get("filter")).toBe("gateway");
    expect(selected.getAll("workspace")).toEqual([authority, "scope:two-prod"]);
    for (const name of ["resource", "resource_workspace", "asset", "asset_workspace"]) expect(selected.has(name)).toBe(false);
    const all = new URLSearchParams(dashboardSelectionSearch(selected.toString(), { mode: "all", refs: [] }));
    expect(all.has("portfolio")).toBe(false);
    expect(all.has("workspace")).toBe(false);
  });
});

describe("bookmarked dashboard ownership and finite resource prefetch", () => {
  const owner = workspace(), other = workspace({
    safeRef: "scope:two-prod", authorityApplicationRef: "scope:two-prod", applicationRef: "application:two",
  });
  const qualifiedAsset = JSON.stringify([authority, environment]);
  function search(values: Record<string, string | undefined>) {
    return new URLSearchParams(Object.entries(values)
      .filter((entry): entry is [string, string] => entry[1] !== undefined)).toString();
  }
  function asset(changes: Record<string, unknown> = {}) {
    return {
      asset_ref: "asset:gateway", application_ref: authority, canonical_application_ref: application,
      authority_scope_ref: authority, environment, instance: instance(), ...changes,
    } as EnterpriseInsights["assets"]["items"][number];
  }
  function ownedSnapshot() {
    const data = insights(), operational = operations();
    data.assets.items = [asset()];
    operational.groups = [{ instances: [instance(), instance({ resource_ref: "entry:other" })] }] as OperationsDashboard["groups"];
    return {
      workspace: owner, insights: checkWorkspaceInsights(data, owner),
      operations: checkWorkspaceOperations(operational, owner),
    };
  }

  it("prioritizes only the exact authorized selected owner and ignores the display order", () => {
    const bookmark = search({ resource: "entry:gateway", resource_workspace: authority });
    expect(bookmarkedDashboardWorkspace(bookmark, [other, owner])).toBe(owner);
    expect(bookmarkedDashboardWorkspace(bookmark, [other])).toBeUndefined();
    expect(bookmarkedDashboardWorkspace(search({ asset: "asset:gateway", asset_workspace: qualifiedAsset }), [other, owner])).toBe(owner);
    expect(bookmarkedDashboardWorkspace(search({
      resource: "entry:gateway", resource_workspace: authority,
      asset: "asset:gateway", asset_workspace: qualifiedAsset,
    }), [other, owner])).toBe(owner);
  });

  it.each([
    { resource: "entry:gateway" },
    { resource: "entry:gateway", resource_workspace: "scope:foreign" },
    { asset: "asset:gateway" },
    { asset: "asset:gateway", asset_workspace: JSON.stringify([authority, "environment:foreign"]) },
    { resource: "entry:gateway", resource_workspace: other.safeRef, asset: "asset:gateway", asset_workspace: qualifiedAsset },
    { resource: "entry:gateway", resource_workspace: "scope:foreign", asset: "asset:gateway", asset_workspace: qualifiedAsset },
    { resource: "entry:gateway", asset: "asset:gateway", asset_workspace: qualifiedAsset },
    { resource: "entry:gateway", resource_workspace: authority, asset: "asset:gateway" },
  ])("cannot choose a preferred owner from unqualified, foreign or conflicting bookmarks: %j", values => {
    expect(bookmarkedDashboardWorkspace(search(values), [other, owner])).toBeUndefined();
  });

  it("rejects an ambiguous canonical asset qualifier while accepting an exact composite authority", () => {
    const secondAuthority = workspace({ safeRef: "scope:one-alt-prod", authorityApplicationRef: "scope:one-alt-prod" });
    const selected = [owner, secondAuthority];
    expect(bookmarkedDashboardWorkspace(search({
      asset: "asset:gateway", asset_workspace: JSON.stringify([application, environment]),
    }), selected)).toBeUndefined();
    expect(bookmarkedDashboardWorkspace(search({ asset: "asset:gateway", asset_workspace: qualifiedAsset }), selected)).toBe(owner);
  });

  it("prefetches only the exact resource returned in the validated owner snapshot", () => {
    const snapshot = ownedSnapshot();
    expect(bookmarkedResourceInstances(search({ resource: "entry:gateway", resource_workspace: authority }), snapshot))
      .toEqual([snapshot.insights.assets.items[0].instance]);
    for (const values of [
      { resource: "entry:gateway" },
      { resource: "entry:gateway", resource_workspace: other.safeRef },
      { resource: "https://foreign.invalid/v1/control", resource_workspace: authority },
      { resource: "/v1/control/events?scope_ref=foreign", resource_workspace: authority },
    ]) expect(bookmarkedResourceInstances(search(values), snapshot)).toEqual([]);
  });

  it("deduplicates one owned resource present in both returned projections and its asset bookmark", () => {
    const snapshot = ownedSnapshot();
    expect(bookmarkedResourceInstances(search({
      resource: "entry:gateway", resource_workspace: authority,
      asset: "asset:gateway", asset_workspace: qualifiedAsset,
    }), snapshot).map(value => value.resource_ref)).toEqual(["entry:gateway"]);
  });

  it("does not invent an instance for an absent, unqualified or ambiguous asset", () => {
    const snapshot = ownedSnapshot();
    for (const values of [
      { asset: "asset:gateway" },
      { asset: "asset:absent", asset_workspace: qualifiedAsset },
      { asset: "asset:gateway", asset_workspace: JSON.stringify([other.safeRef, environment]) },
    ]) expect(bookmarkedResourceInstances(search(values), snapshot)).toEqual([]);
    snapshot.insights.assets.items.push(asset({ instance: instance({ resource_ref: "entry:conflicting" }) }));
    expect(bookmarkedResourceInstances(search({ asset: "asset:gateway", asset_workspace: qualifiedAsset }), snapshot)).toEqual([]);
    snapshot.insights.assets.items = [asset({ instance: null })];
    expect(bookmarkedResourceInstances(search({ asset: "asset:gateway", asset_workspace: qualifiedAsset }), snapshot)).toEqual([]);
  });

  it("rejects foreign response scope or nested coordinates before a bookmarked instance is considered", () => {
    for (const changes of [
      { authority_scope_ref: "scope:foreign" },
      { application_ref: "application:foreign" },
      { environment: "environment:foreign" },
      { instance: instance({ application_ref: "application:foreign" }) },
      { instance: instance({ environment: "environment:foreign" }) },
    ]) {
      const data = insights(); data.assets.items = [asset(changes)];
      expect(() => checkWorkspaceInsights(data, owner)).toThrow(/foreign workspace/);
    }
    const wrongOperations = operations();
    wrongOperations.groups = [{ instances: [instance({ application_ref: "application:foreign" })] }] as OperationsDashboard["groups"];
    expect(() => checkWorkspaceOperations(wrongOperations, owner)).toThrow(/foreign workspace/);
  });
});

describe("dashboard authority", () => {
  it("retains composite authorities separately for environments of the same application", () => {
    const result = dashboardWorkspaces([scope(), scope("scope:one-dev", application, "environment:dev")], principal());
    expect(result.map(row => [row.applicationRef, row.authorityApplicationRef, row.environmentRef])).toEqual([
      [application, authority, environment], [application, "scope:one-dev", "environment:dev"],
    ]);
  });

  it("accepts an exact composite read grant without borrowing a canonical application or environment grant", () => {
    const reader = principal({ action_scope_refs: { "fleet:read": [authority] } });
    expect(dashboardWorkspaceAllowed(reader, workspace(), "fleet:read")).toBe(true);
    expect(dashboardWorkspaceAllowed(principal({ action_scope_refs: {
      "fleet:read": [application, environment],
    } }), workspace(), "fleet:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(reader, workspace({ safeRef: "scope:one-dev", environmentRef: "environment:dev" }), "fleet:read")).toBe(false);
  });

  it("requires the same read action on both coordinates for a legacy workspace", () => {
    const legacy = workspace({ safeRef: application, authorityApplicationRef: application });
    const split = principal({ actions: ["fleet:read", "execute:read"], action_scope_refs: {
      "fleet:read": [application], "execute:read": [environment],
    } });
    expect(dashboardWorkspaceAllowed(split, legacy, "fleet:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(split, legacy, "execute:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(principal({ action_scope_refs: {
      "fleet:read": [application, environment],
    } }), legacy, "fleet:read")).toBe(true);
  });

  it("keeps metadata visibility and Build access separate from operational reads", () => {
    const builder = principal({ actions: ["build:read"], action_scope_refs: { "build:read": [authority] } });
    expect(dashboardWorkspaces([scope()], builder)).toHaveLength(1);
    expect(dashboardWorkspaceAllowed(builder, workspace(), "build:read")).toBe(true);
    expect(dashboardWorkspaceAllowed(builder, workspace(), "fleet:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(undefined, workspace(), "fleet:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(principal(), workspace({ environmentRef: "" }), "fleet:read")).toBe(false);
  });

  it("does not fall back to broad legacy scope_refs when action-specific grants exist", () => {
    expect(dashboardWorkspaceAllowed(principal({ action_scope_refs: {} }), workspace(), "fleet:read")).toBe(false);
    expect(dashboardWorkspaceAllowed(principal({ action_scope_refs: { "*": [authority] } }), workspace(), "fleet:read")).toBe(true);
    expect(dashboardWorkspaceAllowed(principal({ actions: ["*"], action_scope_refs: { "*": [authority] } }), workspace(), "control:read")).toBe(true);
    expect(dashboardWorkspaceAllowed(principal({ action_scope_refs: { "fleet:read": [], "*": ["*"] } }), workspace(), "fleet:read")).toBe(false);
  });
});

describe("dashboard response ownership", () => {
  it("accepts its exact authority response and keeps an application-wide configured row explicit", () => {
    const data = insights();
    data.assets.items = [{ application_ref: authority, environment: null, instance: null }] as EnterpriseInsights["assets"]["items"];
    expect(checkWorkspaceInsights(data, workspace())).toBe(data);
    expect(checkWorkspaceOperations(operations(), workspace())).toBeDefined();
  });

  it.each(["application_ref", "environment"] as const)("rejects a mismatched top-level insight %s", field => {
    const data = insights();
    data[field] = "foreign:coordinate";
    expect(() => checkWorkspaceInsights(data, workspace())).toThrow(/different workspace/);
  });

  it.each(["assets", "finops", "runtime"] as const)("rejects foreign application rows in %s", category => {
    const data = insights();
    const row = { application_ref: "application:foreign", environment };
    if (category === "assets") data.assets.items = [row] as EnterpriseInsights["assets"]["items"];
    else if (category === "finops") data.finops.items = [row] as EnterpriseInsights["finops"]["items"];
    else data.runtime_infrastructure = [row] as EnterpriseInsights["runtime_infrastructure"];
    expect(() => checkWorkspaceInsights(data, workspace())).toThrow(/foreign workspace/);
  });

  it("rejects a nested resource with another workspace's coordinates", () => {
    const data = insights();
    data.assets.items = [{ application_ref: authority, environment,
      instance: instance({ application_ref: "application:foreign" }) }] as EnterpriseInsights["assets"]["items"];
    expect(() => checkWorkspaceInsights(data, workspace())).toThrow(/foreign workspace/);
  });

  it("rejects a runtime record whose canonical application is right but authority scope is foreign", () => {
    const data = insights();
    data.runtime_infrastructure = [{
      application_ref: application, environment, scope_ref: "scope:foreign",
    }] as EnterpriseInsights["runtime_infrastructure"];
    expect(() => checkWorkspaceInsights(data, workspace())).toThrow(/foreign workspace/);
  });

  it("rejects foreign budget, access and attention records before their details can be rendered", () => {
    for (const section of ["budgets", "grants", "routes", "attention"] as const) {
      const data = insights();
      const row = { application_ref: "application:foreign", environment };
      if (section === "budgets") data.finops.budgets = [row] as EnterpriseInsights["finops"]["budgets"];
      else if (section === "grants") data.access.grants = [row] as EnterpriseInsights["access"]["grants"];
      else if (section === "routes") data.access.routes = [row] as EnterpriseInsights["access"]["routes"];
      else data.attention.items = [row] as EnterpriseInsights["attention"]["items"];
      expect(() => checkWorkspaceInsights(data, workspace()), section).toThrow(/foreign workspace/);
    }
  });

  it("does not allow unknown ledger/native environments to be treated as this selected environment", () => {
    const cost = insights();
    cost.finops.items = [{ application_ref: authority, environment: null }] as unknown as EnterpriseInsights["finops"]["items"];
    const runtime = insights();
    runtime.runtime_infrastructure = [{
      application_ref: application, environment: null, scope_ref: authority,
    }] as unknown as EnterpriseInsights["runtime_infrastructure"];
    for (const data of [cost, runtime]) expect(() => checkWorkspaceInsights(data, workspace())).toThrow(/foreign workspace/);
  });

  it("accepts canonical fleet coordinates while rejecting another application's deployment or resource", () => {
    const data = operations();
    data.fleet = [deployment()];
    data.groups = [{ instances: [instance()] }] as OperationsDashboard["groups"];
    expect(checkWorkspaceOperations(data, workspace())).toBe(data);
    data.fleet = [deployment({ application_ref: "application:foreign" })];
    expect(() => checkWorkspaceOperations(data, workspace())).toThrow(/foreign workspace/);
    data.fleet = [];
    data.groups = [{ instances: [instance({ environment: "environment:foreign" })] }] as OperationsDashboard["groups"];
    expect(() => checkWorkspaceOperations(data, workspace())).toThrow(/foreign workspace/);
  });

  it("rejects malformed fleet payloads before inventory can be interpreted as successful", () => {
    for (const fleet of [null, {}, [null], [{}], [deployment({ lineage_refs: null as never })],
      [deployment({ runtime_status: "invented-running" as never })]]) {
      const data = { ...operations(), fleet } as unknown as OperationsDashboard;
      expect(() => checkWorkspaceOperations(data, workspace())).toThrow(/invalid response/);
    }
  });

  it("cannot join identical resource identifiers from distinct selected use cases", () => {
    expect(resourceViewKey(instance(), workspace())).not.toBe(resourceViewKey(instance(), workspace({
      safeRef: "scope:two-prod", authorityApplicationRef: "scope:two-prod", applicationRef: "application:two",
    })));
  });
});


describe("consumer observations are bound before dashboard display", () => {
  const observation = { application_ref: authority, canonical_application_ref: application, environment,
    authority_scope_ref: authority, resource_ref: "resource:consumer" };
  function measured(changes: Record<string, unknown> = {}) {
    return { ...insights(), consumer_operations: [{ application_ref: authority, environment, source: "source:consumer",
      truncated: false, metrics: [{ ...observation, ...changes }], health: [] }] } as unknown as EnterpriseInsights;
  }
  it("accepts exact composite authority while retaining the different canonical application", () => {
    expect(checkWorkspaceInsights(measured(), workspace())).toBeDefined();
  });
  it.each(["application_ref", "canonical_application_ref", "environment", "authority_scope_ref"])("rejects foreign nested %s before exposing consumer details", field => {
    expect(() => checkWorkspaceInsights(measured({ [field]: "foreign:private" }), workspace())).toThrow(/foreign workspace/);
  });
  it("rejects a foreign consumer envelope even if its nested resource matches", () => {
    const value = measured(); value.consumer_operations[0].application_ref = "foreign:private";
    expect(() => checkWorkspaceInsights(value, workspace())).toThrow(/foreign workspace/);
  });
});
