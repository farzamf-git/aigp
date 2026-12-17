import type * as Wire from "./contracts.generated";

export type Asset = Wire.EnterpriseAsset;
export type AssetEdge = Wire.EnterpriseAssetEdge;
export type FinancialObservation = Wire.LedgerCostObservation;
export type EnterpriseInsights = Wire.EnterpriseInsights;

export function insightUrl(application: string, environment: string) {
  if (!application || !environment) throw new Error("Select an authorized application and environment.");
  return `/v1/operations/insights?${new URLSearchParams({ application_ref: application, environment })}`;
}
export function label(value: string) { return value.replaceAll("_", " ").replaceAll("-", " "); }
export function financialAmount(amount: string | null | undefined, currency?: string | null) {
  if (amount == null || !/^-?\d+(?:\.\d+)?$/.test(amount)) return "No amount observed";
  return `${amount}${currency ? ` ${currency}` : ""}`;
}
export function accountingWindowTime(value: string | null | undefined) {
  const instant = value == null ? NaN : Date.parse(value);
  return Number.isFinite(instant) ? new Date(instant).toISOString().replace("T", " ").replace("Z", " UTC")
    : "No accounting time observed";
}
export function currentEvidence(status: string, expiresAt: string | null, now: number) {
  if (!expiresAt) return label(status);
  const expiry = Date.parse(expiresAt);
  return !Number.isFinite(expiry) || expiry <= now ? "Expired observation" : label(status);
}
export type AssetOriginFilters = {
  project?: string;
  layer?: string;
  purpose?: string;
  recordKind?: string;
};
export function assetRecordKind(item: Asset) {
  // An explicit provider inventory source describes provisioned configuration.
  // Ownership tags and catalogue registration never establish deployment.
  if (item.instance?.status_source === "aws:reviewed-platform-inventory") return "provider-inventory";
  if (item.instance?.instance_kind === "deployment") return "deployment-history";
  if (item.registration_status === "configured") return "configured-requirement";
  return item.asset_type === "application" ? "application-record" : "catalogue-registration";
}
export function filterAssets(items: Asset[], search: string, type: string, owner: string, state: string, origin: AssetOriginFilters = {}) {
  const query = search.trim().toLowerCase();
  return items.filter(item => (!type || item.asset_type === type) && (!owner || item.owner_ref === owner)
    && (!state || [item.registration_status, item.admission_status, item.deployment_status, item.infrastructure_status, item.observed_health].includes(state))
    && (!origin.project || item.ownership?.project === origin.project)
    && (!origin.layer || item.ownership?.layer === origin.layer)
    && (!origin.purpose || item.ownership?.purpose === origin.purpose)
    && (!origin.recordKind || assetRecordKind(item) === origin.recordKind)
    && (!query || [item.label, item.asset_ref, item.binding_ref, item.asset_type, item.owner_ref, item.version,
      item.ownership?.project, item.ownership?.layer, item.ownership?.purpose, item.ownership?.source_ref,
      ...Object.entries(item.ownership?.tags ?? {}).flat()].filter(Boolean).join(" ").toLowerCase().includes(query)));
}
export function visibleEdges(edges: AssetEdge[], items: Asset[]) {
  const refs = new Set(items.map(item => item.asset_ref));
  return edges.filter(edge => refs.has(edge.source_asset_ref) && refs.has(edge.target_asset_ref));
}
export function safeAttentionPath(path: string) {
  return /^\/(?:observability|hitl|onboarding|build|control|execute|dashboard)(?:[?][^#]*)?$/.test(path) ? path : "/dashboard?dashboard=health";
}
export function financialClass(kind: string) {
  const titles: Record<string, string> = {
    reservation: "Reservations", "priced-usage": "Priced usage", "shared-infrastructure": "Shared infrastructure",
    billed: "Reconciled billed cost", unclassified: "Unclassified cost",
  };
  return titles[kind] ?? label(kind);
}
export function financialClassDescription(kind: string) {
  const descriptions: Record<string, string> = {
    reservation: "Budget holds and conservative commitments do not establish measured usage or a provider invoice.",
    "priced-usage": "An estimate calculated from recorded usage units and published or configured rates. This is not a reconciled provider invoice; a live observation does not make billing final.",
    "shared-infrastructure": "Separately attributed infrastructure amounts. Keep them separate from application usage and reconciled billing.",
    billed: "Billing reconciled by its owner. Keep it separate from calculated usage, infrastructure attribution and budget reservations.",
    unclassified: "The accounting class is unresolved. This amount does not establish measured usage or reconciled billing.",
  };
  return descriptions[kind] ?? descriptions.unclassified;
}
