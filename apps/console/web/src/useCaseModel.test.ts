import { describe, expect, it } from "vitest";
import type { FleetDeployment, ScopeRef } from "./api";
import { certifiedSetup, checkedFleetInventory, filterUseCases, useCasePortfolio, workspaceCounts, workspaceReadAllowed, workspaceViewAllowed, type PortfolioPrincipal } from "./useCaseModel";

const now = Date.parse("2026-10-22T00:00:00Z");
const scope = (safe_ref: string, application_ref: string, environment_ref: string, security_domain_ref = "domain:one"): ScopeRef => ({
  safe_ref, application_ref, environment_ref, security_domain_ref, scope_type: "application", display_name: application_ref,
  environment: environment_ref, parent_ref: null,
});
const principal = (changes: Partial<PortfolioPrincipal> = {}): PortfolioPrincipal => ({
  subject: "actor:reader", actions: ["fleet:read"], scope_refs: ["*"], action_scope_refs: null, console_roles: ["observer"],
  visible_sections: ["overview", "fleet"], hardening_profile: "demo", ...changes,
});
const row = (application_ref = "application:sample", environment = "environment:prod", changes: Partial<FleetDeployment> = {}): FleetDeployment => ({
  application_ref, environment, deployment_ref: "deployment:one", deployment_status: "current", release_id: "release:2",
  system_ref: "system:one", target_ref: "target:one", runtime_status: "unknown", runtime_observation_ref: null, runtime_expires_at: null,
  candidate_ref: "candidate:one", review_ref: "review:one", source_revision: "source:one", control_profile_ref: "control:one",
  deployed_by_ref: "actor:one", evidence_refs: [], lineage_refs: [], runtime_owner_ref: null, runtime_source: null, runtime_observed_at: null,
  telemetry_status: "unknown", health_status: "unknown", delivery_setup_snapshot: null, ...changes,
} as FleetDeployment);

describe("authorized use-case portfolio", () => {
  it("rejects malformed inventory before a query can report success or render records", () => {
    for (const value of [null, {}, [null], [1], [{}], [row("application:sample", "environment:prod", { lineage_refs: null as never })],
      [row("application:sample", "environment:prod", { evidence_refs: [1] as never })],
      [row("application:sample", "environment:prod", { runtime_status: "invented-running" as never })],
      [row("application:sample", "environment:prod", { delivery_setup_snapshot: { application_ref: "application:sample" } as never })]])
      expect(() => checkedFleetInventory(value)).toThrow("Deployment inventory returned an invalid response.");
    expect(checkedFleetInventory([])).toEqual([]);
    expect(checkedFleetInventory([row()])).toHaveLength(1);
  });
  it("keeps allocated environment scopes distinct under one canonical application", () => {
    const scopes = [scope("scope:prod", "application:sample", "environment:prod"), scope("scope:dev", "application:sample", "environment:dev")];
    const groups = useCasePortfolio(scopes, [row(), row("application:sample", "environment:dev", { deployment_ref: "deployment:dev" })], principal());
    expect(groups).toHaveLength(1);
    expect(groups[0].workspaces.map(item => item.safeRef)).toEqual(["scope:prod", "scope:dev"]);
    expect(groups[0].workspaces.map(item => item.deployments[0].deployment_ref)).toEqual(["deployment:one", "deployment:dev"]);
  });
  it("resolves legacy environment parents within the same security domain", () => {
    const scopes: ScopeRef[] = [
      { safe_ref: "env:foreign", scope_type: "environment", display_name: "Production", parent_ref: null, environment: "prod", security_domain_ref: "domain:foreign" },
      { safe_ref: "env:owned", scope_type: "environment", display_name: "Production", parent_ref: null, environment: "prod", security_domain_ref: "domain:one" },
      { safe_ref: "app:legacy", scope_type: "application", display_name: "Legacy", parent_ref: "env:owned", environment: "prod", security_domain_ref: "domain:one" },
    ];
    const workspace = useCasePortfolio(scopes, [], principal())[0].workspaces[0];
    expect(workspace.environmentRef).toBe("env:owned");
    expect(workspace.environmentLabel).toBe("Production");
  });
  it("withholds fleet records when domain or workspace ownership is ambiguous or absent", () => {
    const one = scope("scope:one", "application:sample", "environment:prod");
    const two = scope("scope:two", "application:sample", "environment:prod", "domain:two");
    const groups = useCasePortfolio([one, two], [row(), row("application:rogue", "environment:prod", { deployment_ref: "deployment:rogue" })], principal());
    expect(groups).toHaveLength(2);
    expect(groups.flatMap(group => group.workspaces.flatMap(item => item.deployments))).toEqual([]);
    expect(groups.flatMap(group => group.workspaces.map(item => item.inventoryJoinStatus))).toEqual(["ambiguous", "ambiguous"]);
    expect(filterUseCases(groups, "", "", "registered", true, now)).toEqual([]);
    expect(filterUseCases(groups, "", "", "unobserved", true, now)).toEqual([]);
    expect(useCasePortfolio([one, { ...one, environment_ref: "environment:conflict" }], [row()], principal())).toEqual([]);
  });
  it("deduplicates identical deployments and withholds contradictory records of the same deployment", () => {
    const scopes = [scope("scope:one", "application:sample", "environment:prod")];
    const identical = useCasePortfolio(scopes, [row(), row()], principal());
    expect(identical[0].workspaces[0].deployments).toHaveLength(1);
    const conflicting = useCasePortfolio(scopes, [row(), row("application:sample", "environment:other")], principal());
    expect(conflicting[0].workspaces[0].deployments).toEqual([]);
    expect(conflicting[0].workspaces[0].inventoryJoinStatus).toBe("conflicting-records");
    expect(filterUseCases(conflicting, "", "", "attention", true, now)).toEqual([]);
  });
  it("retains the global inventory for every uniquely owned authorized pair, including nonselected applications", () => {
    const scopes = [
      scope("scope:prod", "application:sample", "environment:prod"),
      scope("scope:dev", "application:sample", "environment:dev"),
      scope("scope:other", "application:other", "environment:prod"),
    ];
    const groups = useCasePortfolio(scopes, [
      row(), row("application:sample", "environment:dev", { deployment_ref: "deployment:dev" }),
      row("application:other", "environment:prod", { deployment_ref: "deployment:other" }),
    ], principal());
    expect(groups.flatMap(group => group.workspaces.map(item => item.inventoryJoinStatus))).toEqual(["resolved", "resolved", "resolved"]);
    expect(groups.flatMap(group => group.workspaces.map(item => workspaceCounts(item, now).registered))).toEqual([1, 1, 1]);
    expect(filterUseCases(groups, "", "", "registered", true, now).flatMap(group => group.workspaces)).toHaveLength(3);
  });
  it("requires the same read action on both canonical coordinates and never borrows another role's grant", () => {
    const scopes = [scope("scope:one", "application:sample", "environment:prod")];
    const permissions = principal({ actions: ["fleet:read", "execute:read"], action_scope_refs: {
      "fleet:read": ["application:sample"], "execute:read": ["environment:prod"],
    } });
    const workspace = useCasePortfolio(scopes, [row()], permissions)[0].workspaces[0];
    expect(workspace.canObserve).toBe(false);
    expect(workspace.deployments).toEqual([]);
    expect(workspaceReadAllowed(principal({ actions: ["fleet:read"], action_scope_refs: { "fleet:read": ["scope:one", "environment:prod"] } }), workspace, "fleet:read")).toBe(false);
    expect(workspaceReadAllowed(principal({ action_scope_refs: { "fleet:read": ["application:sample", "environment:prod"] } }), workspace, "fleet:read")).toBe(true);
  });
  it("allows application-only Build views but requires allocated UI scope and canonical runtime scope for operations", () => {
    const workspace = useCasePortfolio([scope("scope:one", "application:sample", "environment:prod")], [], principal())[0].workspaces[0];
    expect(workspaceViewAllowed(principal({ actions: ["build:read"], action_scope_refs: { "build:read": ["application:sample", "scope:one"] } }), workspace, "build:read")).toBe(true);
    expect(workspaceViewAllowed(principal({ action_scope_refs: { "fleet:read": ["application:sample", "environment:prod"] } }), workspace, "fleet:read")).toBe(false);
  });
  it("does not interpret a verified registration as running, and expires actual observations", () => {
    const workspace = useCasePortfolio([scope("scope:one", "application:sample", "environment:prod")], [row()], principal())[0].workspaces[0];
    expect(workspaceCounts(workspace, now)).toEqual({ registered: 1, running: 0, attention: 1, unobserved: 1 });
    workspace.deployments[0] = row("application:sample", "environment:prod", {
      runtime_status: "running", runtime_observation_ref: "observation:one", runtime_expires_at: "2026-10-22T00:01:00Z",
      telemetry_status: "fresh", health_status: "healthy",
    });
    expect(workspaceCounts(workspace, now).running).toBe(1);
    expect(workspaceCounts(workspace, now + 120_000).running).toBe(0);
  });
  it("filters only owned workspaces and refuses observed-state filters without an observation read", () => {
    const groups = useCasePortfolio([scope("scope:one", "application:sample", "environment:prod")], [row()], principal());
    expect(filterUseCases(groups, "sample", "environment:prod", "registered", true, now)).toHaveLength(1);
    expect(filterUseCases(groups, "sample", "", "registered", false, now)).toEqual([]);
    expect(filterUseCases(groups, "other", "", "all", true, now)).toEqual([]);
    expect(filterUseCases(groups, "", "", "unobserved", true, now)).toHaveLength(1);
  });
  it("rejects another application's setup metadata and shows certified use-case names only on exact bindings", () => {
    const setup = { application_ref: "application:sample", system_ref: "system:one", use_case: "Sample workload", owner_ref: "owner:one" } as NonNullable<FleetDeployment["delivery_setup_snapshot"]>;
    expect(certifiedSetup(row("application:sample", "environment:prod", { delivery_setup_snapshot: { ...setup, application_ref: "application:rogue" } }))).toBeUndefined();
    const groups = useCasePortfolio([scope("scope:one", "application:sample", "environment:prod")], [row("application:sample", "environment:prod", { delivery_setup_snapshot: setup })], principal());
    expect(groups[0].label).toBe("Sample workload");
    expect(filterUseCases(groups, "owner:one", "", "all", true, now)).toHaveLength(1);
  });
});
