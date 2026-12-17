// Dashboards model: the dashboard tabs and their search params, capability groups, and the fleet and resource facts
// the screens show. Pure functions only; unknown values stay "Not recorded" or unknown, never a default.
import type { FleetDeployment } from "./api";
import type { ResourceInstance } from "./contracts.generated";
import { platformCatalog, type HarnessEntry } from "./platformCatalog";

// The dashboard tabs, and the choices shown for them in order.
export type DashboardTab = "usecases" | "fleet" | "assets" | "access" | "health" | "finops" | "models" | "activities" | "maintenance";
export const DASHBOARD_CHOICES: { id: DashboardTab; label: string; description: string }[] = [
  { id: "usecases", label: "Use cases", description: "Assigned applications, distinct environments, and their exact deployment observations." },
  { id: "fleet", label: "Fleet architecture", description: "Enterprise groups, configured bindings, and registered deployments." },
  { id: "assets", label: "Assets", description: "Authorized agents, services, contracts, models and their registered relationships." },
  { id: "access", label: "Access & routes", description: "Distinct identity layers, effective scoped grants and configured enforcement boundaries." },
  { id: "health", label: "Health & attention", description: "Unhealthy or stale observations and waiting human decisions." },
  { id: "finops", label: "FinOps", description: "Attributed cost observations, their time windows, and billing sources." },
  { id: "models", label: "Models", description: "Configured inference and runtime requirements." },
  { id: "activities", label: "Activities", description: "Recent work, pending handoffs, and links to their owning workspaces." },
  { id: "maintenance", label: "Maintenance", description: "Administrator review of unused candidates and deployment reviews." },
];
// The dashboard tab from ?dashboard=, or undefined when absent or unknown.
export function dashboardTab(search: string): DashboardTab | undefined {
  const value = new URLSearchParams(search).get("dashboard");
  return DASHBOARD_CHOICES.find(choice => choice.id === value)?.id;
}
// The search string with ?dashboard= set, or removed for an unknown tab.
export function dashboardSearch(search: string, tab: string) {
  const query = new URLSearchParams(search);
  if (DASHBOARD_CHOICES.some(choice => choice.id === tab)) query.set("dashboard", tab);
  else query.delete("dashboard");
  return query.toString();
}
// The search string with ?resource= set, or removed when empty.
export function resourceSearch(search: string, resourceRef: string) {
  const query = new URLSearchParams(search);
  if (resourceRef) query.set("resource", resourceRef); else query.delete("resource");
  return query.toString();
}

// Presentation groups retain all canonical capabilities. They do not imply that
// an adopter has installed or connected an instance of any listed capability.
export const OPERATION_GROUPS = [
  { id: "core", label: "Core & composition", domains: ["platform"] },
  { id: "shared", label: "Shared foundations", domains: ["shared"] },
  { id: "governance", label: "Governance", domains: ["governance"] },
  { id: "control_plane", label: "Control services", domains: ["control_plane"] },
  { id: "runtimes", label: "Runtimes & execution", domains: ["execution"] },
  { id: "delivery", label: "Delivery & releases", domains: ["delivery"] },
] as const;
// The catalogue capabilities of one presentation group; an unknown group has none.
export function groupCapabilities(groupId: string): HarnessEntry[] {
  const group = OPERATION_GROUPS.find(item => item.id === groupId);
  return group ? platformCatalog.filter(entry => (group.domains as readonly string[]).includes(entry.domain)) : [];
}

// True unless the runtime is observed running, healthy, with fresh telemetry and an unexpired observation.
export function deploymentNeedsAttention(item: FleetDeployment, now = Date.now()) {
  return item.runtime_status !== "running" || !item.runtime_observation_ref || !["healthy", "passed"].includes(item.health_status)
    || item.telemetry_status !== "fresh" || !item.runtime_expires_at
    || !Number.isFinite(Date.parse(item.runtime_expires_at)) || Date.parse(item.runtime_expires_at) <= now;
}
// The observation status text: none, expired, or the observed runtime status.
export function deploymentObservation(item: FleetDeployment, now = Date.now()) {
  const expiry = item.runtime_expires_at ? Date.parse(item.runtime_expires_at) : NaN;
  if (!item.runtime_observation_ref) return "No runtime observation";
  if (!Number.isFinite(expiry) || expiry <= now || item.telemetry_status === "stale") return "Observation expired";
  return item.runtime_status === "running" ? "Observed running" : item.runtime_status === "stopped" ? "Observed stopped" : "Runtime status unknown";
}
// The value, or "Not recorded" when empty.
export function displayUnknown(value: string | null | undefined) {
  return value?.trim() ? value : "Not recorded";
}
// A local time for a parseable timestamp, else "Not recorded".
export function recordedTime(value?: string | null) {
  return value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString() : "Not recorded";
}
// How long a human review has waited; an unreadable time stays unknown.
export function waitingText(createdAt: string, now = Date.now()) {
  const minutes = Math.floor((now - Date.parse(createdAt)) / 60_000);
  if (!Number.isFinite(minutes) || minutes < 0) return "Unknown";
  return minutes < 60 ? `${minutes} min` : minutes < 2880 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 1440)} d`;
}
// Label and value rows for a resource instance's facts table.
export function resourceFactRows(instance: ResourceInstance, now = Date.now()): [string, string][] {
  const binding = instance.instance_kind === "configured-binding";
  const rows: [string, string][] = [
    ["Capability", instance.capability], ["Version", displayUnknown(instance.version)],
    ["Application", instance.application_ref], ["Environment", instance.environment ?? "Application-wide baseline"],
    ["Record type", instance.instance_kind.replaceAll("-", " ")], ["Status source", instance.status_source],
  ];
  if (instance.ownership) rows.push(
    ["Project", instance.ownership.project],
    ["Asset layer", instance.ownership.layer],
    ["Purpose", instance.ownership.purpose],
    ["Ownership source", instance.ownership.source_ref],
    ...Object.entries(instance.ownership.tags).map(([key, value]): [string, string] => [`Tag · ${key}`, value]),
  );
  if (instance.inventory) {
    const observed = Date.parse(instance.inventory.observed_at), expiry = Date.parse(instance.inventory.expires_at);
    rows.push(
      ["Inventory source", instance.inventory.source_ref],
      ["Inventory observed", recordedTime(instance.inventory.observed_at)],
      ["Inventory valid until", recordedTime(instance.inventory.expires_at)],
      ["Resource type", instance.inventory.resource_type],
      ["Inventory snapshot", !Number.isFinite(observed) || !Number.isFinite(expiry) || observed > now || expiry <= now
        ? "Snapshot expired or unavailable" : instance.inventory.infrastructure_status.replaceAll("-", " ")],
    );
  }
  if (binding) {
    if (instance.system_ref) rows.push(["System", instance.system_ref]);
    if (instance.owner_ref) rows.push(["Owner", instance.owner_ref]);
    if (instance.provider) rows.push(["Configured provider", instance.provider]);
    if (instance.model_refs.length) rows.push(["Inference bindings", instance.model_refs.join(", ")]);
    if (instance.runtime_refs.length) rows.push(["Runtime requirements", instance.runtime_refs.join(", ")]);
    // Bindings record control intent. Runtime heartbeats, deployment cost,
    // location and SDK versions belong to deployed/observed instances.
    return rows;
  }
  const setup = instance.delivery_setup_snapshot;
  rows.push(
    ["Use case", displayUnknown(instance.use_case)], ["Owner", displayUnknown(instance.owner_ref)],
    ["Provider", displayUnknown(instance.provider)], ["Location", displayUnknown(instance.location_ref)],
    [instance.inventory ? "Runtime observed" : "Observed", recordedTime(instance.observed_at)],
    [instance.inventory ? "Runtime valid until" : "Valid until", instance.expires_at ? recordedTime(instance.expires_at) : "No validity window recorded"],
  );
  if (instance.instance_kind === "deployment" || setup || instance.runtime_refs.length) rows.push(
    ["SDK release", setup?.sdk_ref ?? "No certified delivery setup recorded"],
    ["Runtime", setup?.runtime_ref ?? (instance.runtime_refs.join(", ") || "No runtime binding recorded")],
    ["Orchestration", setup?.orchestration_ref ?? "No orchestration selection recorded"],
  );
  const cost = instance.cost;
  rows.push(["Current cost", !cost ? "No billing observation recorded"
    : !Number.isFinite(Date.parse(cost.expires_at)) || Date.parse(cost.expires_at) <= now
      ? "Observation expired · refresh billing evidence"
      : `${cost.amount.toFixed(2)} ${cost.currency}`]);
  return rows;
}
// The deployments built from one source revision.
export function sourceLinkedDeployments(source: string, rows: FleetDeployment[]) {
  return rows.filter(row => row.source_revision === source);
}
