// Unit tests for the dashboards model: capability groups and deployment facts.
import { describe, expect, it } from "vitest";
import { dashboardSearch, dashboardTab, deploymentNeedsAttention, deploymentObservation, displayUnknown,
  groupCapabilities, OPERATION_GROUPS, resourceFactRows, resourceSearch, sourceLinkedDeployments, waitingText } from "./operationsModel";
import { platformCatalog } from "./platformCatalog";
import type { FleetDeployment } from "./api";
import type { ResourceInstance } from "./contracts.generated";

const now = Date.parse("2026-10-20T00:00:00Z");
const row = (fields: Partial<FleetDeployment> = {}) => ({
  runtime_status: "running", telemetry_status: "fresh", health_status: "healthy",
  runtime_observation_ref: "observation:owned", runtime_expires_at: "2026-10-20T00:05:00Z", ...fields,
} as FleetDeployment);

describe("operations facts", () => {
  it("keeps every catalog entry in exactly one architectural group", () => {
    const names = OPERATION_GROUPS.flatMap(group => groupCapabilities(group.id).map(entry => entry.name));
    expect(names.slice().sort()).toEqual(platformCatalog.map(entry => entry.name).sort());
    expect(new Set(names).size).toBe(platformCatalog.length);
    expect(groupCapabilities("unknown")).toEqual([]);
  });
  it("does not interpret deployment success, missing inventory or stale health as current health", () => {
    expect(deploymentNeedsAttention(row(), now)).toBe(false);
    expect(deploymentNeedsAttention(row({ runtime_expires_at: "2026-10-19T23:59:00Z" }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ runtime_expires_at: null }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ health_status: "unknown" }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ telemetry_status: "unknown" }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ runtime_status: "stopped" }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ runtime_status: "unknown" }), now)).toBe(true);
    expect(deploymentNeedsAttention(row({ runtime_observation_ref: null }), now)).toBe(true);
    expect(deploymentObservation(row({ runtime_observation_ref: null }), now)).toBe("No runtime observation");
    expect(deploymentObservation(row({ runtime_expires_at: "invalid" }), now)).toBe("Observation expired");
    expect(deploymentObservation(row(), now)).toBe("Observed running");
  });
  it("distinguishes metadata that was not recorded and binds package deployment matches to exact source", () => {
    expect(displayUnknown(null)).toBe("Not recorded");
    expect(displayUnknown(" ")).toBe("Not recorded");
    expect(displayUnknown("owner:team")).toBe("owner:team");
    const rows = [row({ source_revision: "abc" }), row({ source_revision: "abcd" })];
    expect(sourceLinkedDeployments("abc", rows)).toEqual([rows[0]]);
  });
  it("does not request runtime and billing facts from a configured contract binding", () => {
    const binding = {
      capability: "contracts", instance_kind: "configured-binding", version: "1",
      application_ref: "application:reference", environment: null, status_source: "enterprise-control-binding",
      system_ref: null, owner_ref: null, provider: null, model_refs: [], runtime_refs: [],
    } as unknown as ResourceInstance;
    const facts = Object.fromEntries(resourceFactRows(binding, now));
    expect(facts.Version).toBe("1");
    expect(facts.Environment).toBe("Application-wide baseline");
    for (const field of ["Current cost", "Location", "SDK release", "Runtime", "Orchestration", "Observed", "Valid until", "Use case"])
      expect(facts[field]).toBeUndefined();
    expect(Object.values(facts)).not.toContain("Unknown");
  });
  it("shows attributed ownership and actual tags without converting platform purpose into runtime health", () => {
    const registered = {
      capability: "gateway", instance_kind: "registered-resource", version: null,
      application_ref: "application:platform", environment: "environment:shared",
      status_source: "aws:reviewed-platform-inventory", status: "registered", model_refs: [], runtime_refs: [],
      ownership: { project: "AIGP", layer: "platform", purpose: "operational",
        source_ref: "inventory:reviewed", tags: { "aigp:capability": "console" } },
    } as unknown as ResourceInstance;
    const facts = Object.fromEntries(resourceFactRows(registered, now));
    expect(facts.Project).toBe("AIGP");
    expect(facts["Asset layer"]).toBe("platform");
    expect(facts.Purpose).toBe("operational");
    expect(facts["Ownership source"]).toBe("inventory:reviewed");
    expect(facts["Tag · aigp:capability"]).toBe("console");
    expect(facts.Observed).toBe("Not recorded");
    expect(facts["Current cost"]).toBe("No billing observation recorded");
    expect(facts.Health).toBeUndefined();
    const inventory = { source_ref: "cloudformation:exact-stack", observed_at: "2026-10-19T23:55:00Z",
      expires_at: "2026-10-20T00:05:00Z", infrastructure_status: "ready", resource_type: "AWS::ApiGatewayV2::Api" } as ResourceInstance["inventory"];
    const providerFacts = Object.fromEntries(resourceFactRows({ ...registered, inventory }, now));
    expect(providerFacts["Inventory snapshot"]).toBe("ready");
    expect(providerFacts["Inventory source"]).toBe("cloudformation:exact-stack");
    expect(providerFacts["Resource type"]).toBe("AWS::ApiGatewayV2::Api");
    expect(providerFacts["Runtime observed"]).toBe("Not recorded");
    expect(providerFacts.Observed).toBeUndefined();
    expect(Object.fromEntries(resourceFactRows({ ...registered, inventory }, now + 600_000))["Inventory snapshot"]).toBe("Snapshot expired or unavailable");
  });
  it("explains absent observations and expired billing only on actual deployed instances", () => {
    const deployed = {
      capability: "orchestration", instance_kind: "deployment", version: "release:1",
      application_ref: "application:reference", environment: "environment:reference",
      status_source: "verified-deployment-history-no-runtime-heartbeat", model_refs: [], runtime_refs: [],
      cost: null, delivery_setup_snapshot: null, observed_at: null, expires_at: null,
    } as unknown as ResourceInstance;
    let facts = Object.fromEntries(resourceFactRows(deployed, now));
    expect(facts["Current cost"]).toBe("No billing observation recorded");
    expect(facts["SDK release"]).toBe("No certified delivery setup recorded");
    facts = Object.fromEntries(resourceFactRows({ ...deployed, cost: {
      amount: 12.5, currency: "USD", expires_at: "2026-10-19T23:00:00Z",
    } as ResourceInstance["cost"] }, now));
    expect(facts["Current cost"]).toBe("Observation expired · refresh billing evidence");
  });
});
describe("operations deep links", () => {
  it("starts without a dashboard and preserves resource selection and unrelated repeated query fields", () => {
    expect(dashboardTab("")).toBeUndefined();
    expect(dashboardTab("?dashboard=unsupported")).toBeUndefined();
    expect(dashboardTab("?resource=resource:one")).toBeUndefined();
    expect(dashboardTab("?dashboard=finops")).toBe("finops");
    expect(dashboardTab("?dashboard=activities")).toBe("activities");
    expect(dashboardTab("?dashboard=maintenance")).toBe("maintenance");
    const query = new URLSearchParams(dashboardSearch("?resource=resource%3Aone&tag=a&tag=b", "health"));
    expect(query.get("resource")).toBe("resource:one");
    expect(query.getAll("tag")).toEqual(["a", "b"]);
    expect(dashboardTab(`?${query}`)).toBe("health");
    expect(new URLSearchParams(resourceSearch(query.toString(), "resource:two")).get("dashboard")).toBe("health");
    expect(new URLSearchParams(resourceSearch(query.toString(), "")).has("resource")).toBe(false);
    expect(new URLSearchParams(dashboardSearch(query.toString(), "")).has("dashboard")).toBe(false);
  });
});

describe("waitingText", () => {
  const now = Date.parse("2026-12-12T10:00:00Z");
  it("shows minutes, hours and days, and keeps bad times unknown", () => {
    expect(waitingText("2026-12-12T09:48:00Z", now)).toBe("12 min");
    expect(waitingText("2026-12-12T07:00:00Z", now)).toBe("3 h");
    expect(waitingText("2026-12-09T10:00:00Z", now)).toBe("3 d");
    expect(waitingText("not a time", now)).toBe("Unknown");
    expect(waitingText("2026-12-12T11:00:00Z", now)).toBe("Unknown");
  });
});
