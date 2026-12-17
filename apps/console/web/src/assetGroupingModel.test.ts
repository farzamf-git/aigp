import { describe, expect, it } from "vitest";
import type { EnterpriseInsights } from "./contracts.generated";
import type { Asset, AssetEdge } from "./enterpriseInsightsModel";
import { filterAssets } from "./enterpriseInsightsModel";
import { ASSET_GROUPINGS, assetCatalogueView, assetRowKey, assetWorkspaceKey, assetWorkspaceLabel, groupAssets, visibleScopedEdges } from "./assetGroupingModel";

function asset(fields: Partial<Asset> = {}): Asset {
  return {
    asset_ref: "asset:one", binding_ref: "binding:one", label: "A registered asset", asset_type: "agent",
    application_ref: "application:one", environment: "environment:prod", group_id: "execution",
    registration_status: "registered", admission_status: "unavailable", deployment_status: "unavailable",
    observed_health: "unknown", infrastructure_status: "unavailable", source: "inventory:controlled",
    authority_scope_ref: null, canonical_application_ref: null, provider_binding_ref: null, instance: null,
    owner_ref: null, ownership: null, use_case_ref: null, version: null, lineage_refs: [],
    risk: null, risk_source: null, risk_observed_at: null, ...fields,
  };
}
function snapshot(items: Asset[], edges: AssetEdge[] = []): EnterpriseInsights {
  return {
    application_ref: items[0]?.application_ref ?? "application:one",
    environment: items[0]?.environment ?? "environment:prod",
    assets: { items, edges, source: "inventory:controlled", truncated: false },
  } as EnterpriseInsights;
}
const edge = { edge_ref: "edge:one", source_asset_ref: "asset:one", target_asset_ref: "asset:gateway",
  relationship: "requires", source: "inventory:controlled", evidence_refs: [] } satisfies AssetEdge;

describe("authorized asset grouping", () => {
  it("retains every matching asset in exactly one group, including unknown architecture", () => {
    const items = [
      asset(), asset({ asset_ref: "asset:gateway", group_id: "control_plane", asset_type: "gateway" }),
      asset({ asset_ref: "asset:future", group_id: "future-domain", asset_type: "configuration" }),
    ];
    for (const option of ASSET_GROUPINGS) {
      const groups = groupAssets(items, option.value);
      expect(groups.reduce((count, group) => count + group.items.length, 0)).toBe(items.length);
      expect(new Set(groups.flatMap(group => group.items.map(assetRowKey))).size).toBe(items.length);
    }
    const architecture = groupAssets(items, "architecture");
    expect(architecture.find(group => group.key === "runtimes")?.items).toEqual([items[0]]);
    expect(architecture.find(group => group.key === "control_plane")?.items).toEqual([items[1]]);
    expect(architecture.find(group => group.key === "other")?.items).toEqual([items[2]]);
  });

  it("groups equal use-case labels by exact workspace rather than joining permissions or names", () => {
    const one = asset(), two = asset({ application_ref: "application:two" }),
      dev = asset({ environment: "environment:dev" });
    const labels = { "application:one|environment:prod": "Assistant", "application:two|environment:prod": "Assistant" };
    expect(assetWorkspaceLabel(one, labels)).toBe("Assistant");
    expect(assetWorkspaceKey(one)).not.toBe(assetWorkspaceKey(two));
    const groups = groupAssets([one, two, dev], "use-case", labels);
    expect(groups).toHaveLength(3);
    expect(groups.filter(group => group.label === "Assistant")).toHaveLength(2);
    expect(groups.every(group => group.items.length === 1)).toBe(true);
  });

  it("labels application-wide baselines separately from environment-specific inventory without changing scope", () => {
    const scoped = asset({ authority_scope_ref: "workspace:first" });
    const baseline = asset({ authority_scope_ref: "workspace:first", environment: null });
    const labels = {
      "workspace:first|environment:prod": "Reference application · Reference environment",
      "workspace:first|": "Reference application",
      "workspace:first": "Reference application · Reference environment",
    };
    const groups = groupAssets([scoped, baseline], "use-case", labels);
    expect(groups).toHaveLength(2);
    expect(groups.find(group => group.key === assetWorkspaceKey(baseline))).toMatchObject({
      label: "Reference application · Application-wide baseline",
      detail: "Application-wide baseline", items: [baseline],
    });
    expect(assetWorkspaceLabel(scoped, labels)).toBe("Reference application · Reference environment");
    expect(assetWorkspaceLabel(baseline, { "workspace:first": labels["workspace:first"] }))
      .toBe("application:one · Application-wide baseline");
    expect(assetWorkspaceKey(baseline)).not.toBe(assetWorkspaceKey(scoped));
    expect(baseline.environment).toBeNull();
  });

  it("uses only filtered inventory for group counts and separates operational, reference and validation purpose", () => {
    const owned = (purpose: "operational" | "reference" | "validation") => ({
      project: "AIGP", layer: "platform" as const, purpose, source_ref: "inventory:reviewed", tags: {},
    });
    const items = [asset({ ownership: owned("operational") }),
      asset({ asset_ref: "asset:ref", ownership: owned("reference") }),
      asset({ asset_ref: "asset:validation", ownership: owned("validation") })];
    const filtered = filterAssets(items, "", "", "", "", { purpose: "validation" });
    const groups = groupAssets(filtered, "project");
    expect(groups).toHaveLength(1);
    expect(groups[0].items).toEqual([items[2]]);
    expect(groups[0].purposes).toEqual([{ purpose: "validation", count: 1 }]);
    expect(groupAssets(items, "purpose")).toHaveLength(3);
    expect(groupAssets([asset()], "project")[0].label).toBe("No project recorded");
  });

  it("deduplicates identical projections while retaining equal raw references in different scopes", () => {
    const one = asset(), other = asset({ application_ref: "application:two" });
    const view = assetCatalogueView([snapshot([one]), snapshot([one]), snapshot([other])]);
    expect(view.items).toEqual([one, other]);
    expect(view.conflicts).toBe(0);
    expect(assetRowKey(one)).not.toBe(assetRowKey(other));
    expect(groupAssets(view.items, "use-case")).toHaveLength(2);
  });

  it("does not mistake object key order for conflicting ownership evidence", () => {
    const ownership = { project: "AIGP", layer: "platform" as const, purpose: "operational" as const,
      source_ref: "inventory:reviewed", tags: { project: "AIGP", owner: "Platform" } };
    const one = asset({ ownership });
    const reordered = { ...one, ownership: { ...ownership, tags: { owner: "Platform", project: "AIGP" } } };
    const view = assetCatalogueView([snapshot([one]), snapshot([reordered])]);
    expect(view.items).toEqual([one]);
    expect(view.conflicts).toBe(0);
  });

  it("retains distinct allocated authority when rows use equal canonical application coordinates", () => {
    const instance = { resource_ref: "resource:exact", application_ref: "application:one" } as NonNullable<Asset["instance"]>;
    const one = asset({ instance }), gateway = asset({ asset_ref: "asset:gateway", asset_type: "gateway" });
    const first = { ...snapshot([one, gateway], [edge]), application_ref: "workspace:first" };
    const second = { ...snapshot([one, gateway], [edge]), application_ref: "workspace:second" };
    const labels = {
      "application:one|environment:prod": "Ambiguous canonical label",
      "workspace:first|environment:prod": "First use case",
      "workspace:second|environment:prod": "Second use case",
    };
    const view = assetCatalogueView([first, second]);
    expect(view.items).toHaveLength(4);
    expect(view.conflicts).toBe(0);
    expect(new Set(view.items.map(assetRowKey)).size).toBe(4);
    const groups = groupAssets(view.items, "use-case", labels);
    expect(groups.map(group => group.label)).toEqual(["First use case", "Second use case"]);
    expect(groups.every(group => group.items.length === 2)).toBe(true);
    expect(view.edges).toHaveLength(2);
    expect(visibleScopedEdges(view.edges, groups[0].items)).toHaveLength(1);
    expect(visibleScopedEdges(view.edges, [groups[0].items[0], groups[1].items[1]])).toEqual([]);
    expect(view.items[0].application_ref).toBe(one.application_ref);
    expect(one.authority_scope_ref).toBeNull();
    expect(view.items[0].instance).toBe(one.instance);
  });

  it("excludes conflicting duplicate projections and their relationships without selecting a silent winner", () => {
    const one = asset(), gateway = asset({ asset_ref: "asset:gateway", asset_type: "gateway" });
    const view = assetCatalogueView([snapshot([one, gateway], [edge]), snapshot([{ ...one, observed_health: "healthy" }])]);
    expect(view.conflicts).toBe(1);
    expect(view.items).toEqual([gateway]);
    expect(view.edges).toEqual([]);
  });

  it("keeps exported and displayed relationships within the selected group and exact workspace", () => {
    const one = asset(), gateway = asset({ asset_ref: "asset:gateway", asset_type: "gateway" });
    const other = asset({ application_ref: "application:two" });
    const otherGateway = { ...gateway, application_ref: other.application_ref };
    const view = assetCatalogueView([snapshot([one, gateway], [edge]), snapshot([other, otherGateway], [edge])]);
    expect(view.edges).toHaveLength(2);
    expect(visibleScopedEdges(view.edges, [one, gateway])).toHaveLength(1);
    expect(visibleScopedEdges(view.edges, [one, otherGateway])).toEqual([]);
    expect(visibleScopedEdges(view.edges, [gateway])).toEqual([]);
    expect(assetCatalogueView([snapshot([one], [edge]), snapshot([gateway])]).edges).toEqual([]);
  });

  it("rejects ambiguous raw relationship endpoints and reports bounded source coverage", () => {
    const one = asset(), other = asset({ application_ref: "application:two" });
    const gateway = asset({ asset_ref: "asset:gateway", asset_type: "gateway" });
    const data = snapshot([one, other, gateway], [edge]);
    data.assets.truncated = true;
    const view = assetCatalogueView([data]);
    expect(view.items).toHaveLength(3);
    expect(view.edges).toEqual([]);
    expect(view.truncated).toBe(true);
    expect(view.sources).toEqual(["inventory:controlled"]);
  });
});
