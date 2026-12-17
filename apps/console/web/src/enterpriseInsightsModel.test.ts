import { describe, expect, it } from "vitest";
import { assetRecordKind, currentEvidence, filterAssets, financialAmount, financialClass, financialClassDescription, insightUrl, safeAttentionPath, visibleEdges, type Asset, type AssetEdge } from "./enterpriseInsightsModel";

function asset(fields: Partial<Asset>): Asset {
  return {
    asset_ref: "asset:controlled", binding_ref: "binding:controlled", label: "Controlled asset", asset_type: "agent",
    application_ref: "application:controlled", environment: "environment:controlled", group_id: "execution",
    registration_status: "configured", admission_status: "unavailable", deployment_status: "unavailable",
    observed_health: "unknown", infrastructure_status: "unavailable", source: "inventory:controlled",
    authority_scope_ref: null, canonical_application_ref: null, provider_binding_ref: null, instance: null,
    owner_ref: null, ownership: null, use_case_ref: null, version: null, lineage_refs: [],
    risk: null, risk_source: null, risk_observed_at: null, ...fields,
  };
}
const assets = [
  asset({ asset_ref: "asset:agent", binding_ref: "agent:one", label: "Application assistant", asset_type: "agent", owner_ref: "owner:team", version: "release:1", registration_status: "registered", admission_status: "quarantined" }),
  asset({ asset_ref: "asset:gateway", binding_ref: "gateway:shared", label: "Shared gateway", asset_type: "gateway", group_id: "control_plane", owner_ref: "owner:platform", version: "release:2" }),
];
describe("enterprise evidence presentation", () => {
  it("retains exact scope coordinates and rejects absent workspace selection", () => {
    expect(() => insightUrl("", "environment:one")).toThrow(/authorized application/);
    const url = new URL(insightUrl("application:one", "environment:prod"), "https://console.example");
    expect(url.searchParams.get("application_ref")).toBe("application:one");
    expect(url.searchParams.get("environment")).toBe("environment:prod");
  });
  it("filters only returned rows and removes relationships with filtered endpoints", () => {
    const edges = [{ edge_ref: "edge:one", source_asset_ref: "asset:agent", target_asset_ref: "asset:gateway" },
      { edge_ref: "edge:hidden", source_asset_ref: "asset:agent", target_asset_ref: "asset:not-returned" }] as AssetEdge[];
    expect(filterAssets(assets, "", "", "", "quarantined")).toEqual([assets[0]]);
    expect(filterAssets(assets, "SHARED", "gateway", "owner:platform", "")).toEqual([assets[1]]);
    expect(filterAssets(assets, "", "agent", "owner:platform", "")).toEqual([]);
    expect(visibleEdges(edges, assets)).toEqual([edges[0]]);
    expect(visibleEdges(edges, [assets[0]])).toEqual([]);
  });
  it("separates reviewed provider inventory from registrations and validation without interpreting tags as health", () => {
    const instance: NonNullable<Asset["instance"]> = {
      resource_ref: "resource:platform", capability: "gateway", group_id: "control_plane", label: "Shared gateway",
      application_ref: assets[1].application_ref, environment: assets[1].environment,
      instance_kind: "registered-resource", status: "registered", status_source: "aws:reviewed-platform-inventory",
      provider: "aws", location_ref: "region:controlled", owner_ref: "owner:platform", ownership: null,
      use_case: null, version: null, observed_at: null, expires_at: null, inventory: null,
      cost: null, delivery_setup_snapshot: null, deployment_ref: null, system_ref: null,
      model_refs: [], runtime_refs: [], lineage_refs: [], configuration: {}, configuration_digest: null,
    };
    const provider: Asset = { ...assets[1], asset_ref: "asset:platform", registration_status: "registered",
      infrastructure_status: "ready", deployment_status: "provisioned", observed_health: "unknown",
      ownership: { project: "AIGP", layer: "platform", purpose: "operational",
        source_ref: "inventory:reviewed", tags: { "aigp:capability": "gateway" } },
      instance,
    };
    const validation: Asset = { ...provider, asset_ref: "asset:validation", infrastructure_status: "unavailable",
      deployment_status: "unavailable", ownership: { ...provider.ownership!, purpose: "validation" },
      instance: { ...instance, resource_ref: "resource:validation", status_source: "onboarding:platform-catalogue-registration-only" },
    };
    const returned = [...assets, provider, validation];
    expect(assetRecordKind(provider)).toBe("provider-inventory");
    expect(assetRecordKind(validation)).toBe("catalogue-registration");
    expect(assetRecordKind(assets[1])).toBe("configured-requirement");
    expect(filterAssets(returned, "", "", "", "", { project: "AIGP", layer: "platform", purpose: "operational" })).toEqual([provider]);
    expect(filterAssets(returned, "", "", "", "", { recordKind: "provider-inventory" })).toEqual([provider]);
    expect(filterAssets(returned, "AIGP:CAPABILITY GATEWAY", "", "", "", { purpose: "validation" })).toEqual([validation]);
    expect(filterAssets(returned, "", "", "", "ready")).toEqual([provider]);
    expect(filterAssets(returned, "", "", "", "healthy", { project: "AIGP" })).toEqual([]);
    expect(filterAssets(returned, "", "", "", "", { project: "unreturned-project" })).toEqual([]);
    expect(provider.observed_health).toBe("unknown");
    expect(validation.deployment_status).toBe("unavailable");
  });
  it("preserves decimal strings and distinguishes missing, zero and expired amounts", () => {
    expect(financialAmount(null, "USD")).toBe("No amount observed");
    expect(financialAmount("0.0000", "USD")).toBe("0.0000 USD");
    expect(financialAmount("999999999999999999.1234567", "USD")).toBe("999999999999999999.1234567 USD");
    expect(financialAmount("NaN", "USD")).toBe("No amount observed");
    expect(currentEvidence("fresh", "invalid", Date.now())).toBe("Expired observation");
    expect(currentEvidence("fresh", "2026-10-20T12:00:00Z", Date.parse("2026-10-22T12:00:00Z"))).toBe("Expired observation");
    expect(financialClass("billed")).toBe("Reconciled billed cost");
    expect(financialClass("reservation")).toBe("Reservations");
  });
  it("keeps attention links in authorized Console workspaces", () => {
    expect(safeAttentionPath("/observability?resource=resource%3Aone&environment=environment%3Atest")).toContain("/observability?");
    expect(safeAttentionPath("/control?view=configure")).toBe("/control?view=configure");
    expect(safeAttentionPath("/build?workflow=bundle")).toBe("/build?workflow=bundle");
    for (const value of ["https://untrusted.example", "//untrusted.example", "javascript:alert(1)", "/v1/secret", "/controls"]) {
      expect(safeAttentionPath(value)).toBe("/dashboard?dashboard=health");
    }
  });
  it("distinguishes calculated usage and conservative budget amounts from final billing", () => {
    expect(financialClass("priced-usage")).toBe("Priced usage");
    expect(financialClassDescription("priced-usage")).toMatch(/estimate calculated from recorded usage units/);
    expect(financialClassDescription("priced-usage")).toMatch(/published or configured rates/);
    expect(financialClassDescription("priced-usage")).toMatch(/not a reconciled provider invoice/);
    expect(financialClassDescription("priced-usage")).toMatch(/live observation does not make billing final/);
    expect(financialClassDescription("reservation")).toMatch(/conservative commitments do not establish measured usage/);
    expect(financialClassDescription("billed")).toMatch(/reconciled by its owner/);
    expect(financialClassDescription("unknown-owner-class")).toBe(financialClassDescription("unclassified"));
  });
});
