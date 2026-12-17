import type { EnterpriseInsights } from "./contracts.generated";
import type { Asset, AssetEdge } from "./enterpriseInsightsModel";
import { label } from "./enterpriseInsightsModel";
import { OPERATION_GROUPS } from "./operationsModel";

export type AssetGrouping = "architecture" | "use-case" | "project" | "type" | "purpose";
export const ASSET_GROUPINGS: { value: AssetGrouping; label: string }[] = [
  { value: "architecture", label: "Architecture" },
  { value: "use-case", label: "Use case / environment" },
  { value: "project", label: "Project" },
  { value: "type", label: "Asset type" },
  { value: "purpose", label: "Purpose" },
];
export type AssetGroup = {
  key: string;
  label: string;
  detail: string;
  items: Asset[];
  purposes: { purpose: string; count: number }[];
};
export type ScopedAssetEdge = AssetEdge & {
  source_key: string;
  target_key: string;
  workspace_key: string;
};

// Display keys retain scope coordinates. Labels and project tags never create a
// cross-workspace join or establish authority.
export function assetWorkspaceKey(item: Pick<Asset, "application_ref" | "environment" | "authority_scope_ref">) {
  return JSON.stringify([item.authority_scope_ref ?? item.application_ref, item.environment]);
}
export function assetRowKey(item: Pick<Asset, "application_ref" | "environment" | "asset_ref" | "authority_scope_ref">) {
  return JSON.stringify([item.authority_scope_ref ?? item.application_ref, item.application_ref, item.environment, item.asset_ref]);
}
export function assetWorkspaceLabel(item: Pick<Asset, "application_ref" | "environment" | "authority_scope_ref">,
  workspaceLabels: Record<string, string> = {}) {
  const authority = item.authority_scope_ref ?? item.application_ref;
  if (item.environment == null) {
    const applicationLabel = workspaceLabels[assetWorkspaceKey(item)]
      ?? workspaceLabels[`${authority}|`]
      ?? workspaceLabels[`${item.application_ref}|`]
      ?? item.application_ref;
    return `${applicationLabel} · Application-wide baseline`;
  }
  return workspaceLabels[assetWorkspaceKey(item)]
    ?? workspaceLabels[`${authority}|${item.environment ?? ""}`]
    ?? workspaceLabels[authority]
    ?? workspaceLabels[`${item.application_ref}|${item.environment ?? ""}`]
    ?? workspaceLabels[item.application_ref]
    ?? item.application_ref;
}

function fingerprint(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(fingerprint).join(",")}]`;
  if (value !== null && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map(key => `${JSON.stringify(key)}:${fingerprint(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? String(value);
}

export function assetCatalogueView(insights: EnterpriseInsights[]) {
  const rows = new Map<string, Asset>(), conflicts = new Set<string>();
  const edges = new Map<string, ScopedAssetEdge>();
  for (const insight of insights) {
    // A validated response pins the inventory authority even when its records
    // retain canonical application coordinates. Preserve the actual instance.
    const items = insight.assets.items.map(item => !item.authority_scope_ref && item.application_ref !== insight.application_ref
      ? { ...item, authority_scope_ref: insight.application_ref } : item);
    const local = new Map<string, Asset>(), ambiguous = new Set<string>();
    for (const item of items) {
      const previous = local.get(item.asset_ref);
      if (previous && assetRowKey(previous) !== assetRowKey(item)) {
        local.delete(item.asset_ref);
        ambiguous.add(item.asset_ref);
      } else if (!ambiguous.has(item.asset_ref)) {
        local.set(item.asset_ref, item);
      }
    }
    for (const item of items) {
      const key = assetRowKey(item), existing = rows.get(key);
      if (conflicts.has(key)) continue;
      if (existing && fingerprint(existing) !== fingerprint(item)) {
        // Two disagreeing projections cannot be silently counted as one truth.
        rows.delete(key);
        conflicts.add(key);
      } else {
        rows.set(key, item);
      }
    }
    for (const edge of insight.assets.edges) {
      const source = local.get(edge.source_asset_ref), target = local.get(edge.target_asset_ref);
      if (!source || !target) continue;
      const qualified = {
        ...edge, source_key: assetRowKey(source), target_key: assetRowKey(target),
        workspace_key: JSON.stringify([insight.application_ref, insight.environment]),
      };
      edges.set(JSON.stringify([qualified.workspace_key, edge.edge_ref, qualified.source_key, qualified.target_key]), qualified);
    }
  }
  return {
    items: [...rows.values()],
    edges: [...edges.values()].filter(edge => rows.has(edge.source_key) && rows.has(edge.target_key)),
    conflicts: conflicts.size,
    truncated: insights.some(insight => insight.assets.truncated),
    sources: [...new Set(insights.map(insight => insight.assets.source))],
  };
}

export function groupAssets(items: Asset[], grouping: AssetGrouping, workspaceLabels: Record<string, string> = {}) {
  const groups = new Map<string, AssetGroup>();
  for (const item of items) {
    let key: string, title: string, detail = "";
    if (grouping === "architecture") {
      const architecture = OPERATION_GROUPS.find(group => group.id === (item.group_id === "execution" ? "runtimes" : item.group_id));
      key = architecture?.id ?? "other";
      title = architecture?.label ?? "Other architecture";
      detail = "Recorded architectural ownership";
    } else if (grouping === "use-case") {
      key = assetWorkspaceKey(item);
      title = assetWorkspaceLabel(item, workspaceLabels);
      detail = item.environment ?? "Application-wide baseline";
    } else if (grouping === "project") {
      key = JSON.stringify(item.ownership?.project ?? null);
      title = item.ownership?.project ?? "No project recorded";
      detail = "Attributed project";
    } else if (grouping === "purpose") {
      key = item.ownership?.purpose ?? "unattributed";
      title = item.ownership?.purpose ? label(item.ownership.purpose) : "No purpose recorded";
      detail = "Owner-declared purpose";
    } else {
      key = item.asset_type;
      title = label(item.asset_type);
      detail = "Registered asset type";
    }
    const group = groups.get(key) ?? { key, label: title, detail, items: [], purposes: [] };
    group.items.push(item);
    groups.set(key, group);
  }
  for (const group of groups.values()) {
    const purposes = new Map<string, number>();
    for (const item of group.items) {
      const purpose = item.ownership?.purpose ?? "unattributed";
      purposes.set(purpose, (purposes.get(purpose) ?? 0) + 1);
    }
    group.purposes = [...purposes].sort(([left], [right]) => left.localeCompare(right))
      .map(([purpose, count]) => ({ purpose, count }));
  }
  const architectureOrder = new Map<string, number>(OPERATION_GROUPS.map((group, index) => [group.id, index]));
  return [...groups.values()].sort((left, right) => grouping === "architecture"
    ? (architectureOrder.get(left.key) ?? 99) - (architectureOrder.get(right.key) ?? 99)
    : left.label.localeCompare(right.label) || left.key.localeCompare(right.key));
}

export function visibleScopedEdges(edges: ScopedAssetEdge[], items: Asset[]) {
  const keys = new Set(items.map(assetRowKey));
  return edges.filter(edge => keys.has(edge.source_key) && keys.has(edge.target_key));
}
