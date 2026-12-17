import type { EnterpriseInsights, OperationsDashboard, ResourceInstance, ScopeRef } from "./api";
import { checkedFleetInventory, useCasePortfolio, type PortfolioPrincipal, type UseCaseWorkspace } from "./useCaseModel";
import { assetWorkspaceKey } from "./assetGroupingModel";

export type DashboardWorkspace = UseCaseWorkspace & { authorityApplicationRef: string };
export type DashboardSelection = { mode: "all" | "selected"; refs: string[] };
export function dashboardWorkspaces(scopes: ScopeRef[], principal?: PortfolioPrincipal): DashboardWorkspace[] {
  return useCasePortfolio(scopes, [], principal).flatMap(group => group.workspaces)
    .map(workspace => ({ ...workspace, authorityApplicationRef: workspace.safeRef }));
}
export function dashboardWorkspaceAllowed(principal: PortfolioPrincipal | undefined, workspace: DashboardWorkspace, action: string) {
  if (!principal || !workspace.environmentRef || !principal.actions.some(value => value === action || value === "*")) return false;
  const grants = principal.action_scope_refs
    ? principal.action_scope_refs[action] ?? principal.action_scope_refs["*"] ?? [] : principal.scope_refs;
  const required = workspace.safeRef !== workspace.applicationRef
    ? [workspace.safeRef] : [workspace.applicationRef, workspace.environmentRef];
  return required.every(ref => grants.includes(ref) || grants.includes("*"));
}
export function dashboardSelection(search: string): DashboardSelection {
  const params = new URLSearchParams(search);
  return params.get("portfolio") === "selected"
    ? { mode: "selected", refs: [...new Set(params.getAll("workspace"))] } : { mode: "all", refs: [] };
}
export function dashboardSelectionSearch(search: string, selection: DashboardSelection) {
  const params = new URLSearchParams(search);
  for (const key of ["portfolio", "workspace", "resource", "resource_workspace", "asset", "asset_workspace"]) params.delete(key);
  if (selection.mode === "selected") {
    params.set("portfolio", "selected");
    [...new Set(selection.refs)].sort().forEach(ref => params.append("workspace", ref));
  }
  return params.toString();
}
export function selectedDashboardWorkspaces(workspaces: DashboardWorkspace[], selection: DashboardSelection) {
  return selection.mode === "all" ? workspaces : workspaces.filter(workspace => selection.refs.includes(workspace.safeRef));
}
export function bookmarkedDashboardWorkspace(search: string, selected: DashboardWorkspace[]) {
  const params = new URLSearchParams(search), owners: DashboardWorkspace[] = [];
  if (params.get("resource")) {
    const matches = selected.filter(workspace => workspace.safeRef === params.get("resource_workspace"));
    if (matches.length !== 1) return undefined;
    owners.push(matches[0]);
  }
  if (params.get("asset")) {
    const matches = selected.filter(workspace => [workspace.safeRef, workspace.applicationRef].some(application =>
      JSON.stringify([application, workspace.environmentRef]) === params.get("asset_workspace")));
    if (matches.length !== 1) return undefined;
    owners.push(matches[0]);
  }
  return owners.length && owners.every(owner => owner === owners[0]) ? owners[0] : undefined;
}
export function bookmarkedResourceInstances(search: string, snapshot: {
  workspace: DashboardWorkspace; insights?: EnterpriseInsights; operations?: OperationsDashboard;
}): ResourceInstance[] {
  const params = new URLSearchParams(search), instances = new Map<string, ResourceInstance>();
  if (params.get("resource_workspace") === snapshot.workspace.safeRef && params.get("resource")) {
    for (const instance of [
      ...(snapshot.operations?.groups.flatMap(group => group.instances) ?? []),
      ...(snapshot.insights?.assets.items.flatMap(asset => asset.instance ? [asset.instance] : []) ?? []),
    ]) if (instance.resource_ref === params.get("resource")) instances.set(instance.resource_ref, instance);
  }
  if (params.get("asset") && params.get("asset_workspace")) {
    const matches = snapshot.insights?.assets.items.filter(asset => asset.asset_ref === params.get("asset")
      && assetWorkspaceKey(asset) === params.get("asset_workspace")) ?? [];
    if (matches.length === 1 && matches[0].instance)
      instances.set(matches[0].instance.resource_ref, matches[0].instance);
  }
  return [...instances.values()];
}
export function dashboardWorkspaceLabel(workspace: DashboardWorkspace) { return `${workspace.label} · ${workspace.environmentLabel}`; }
export function checkWorkspaceInsights(data: EnterpriseInsights, workspace: DashboardWorkspace) {
  if (data.application_ref !== workspace.authorityApplicationRef || data.environment !== workspace.environmentRef)
    throw new Error("Dashboard evidence belongs to a different workspace. Refresh this use case.");
  const matches = (row: { application_ref: string; environment?: string | null }) =>
    [workspace.applicationRef, workspace.authorityApplicationRef].includes(row.application_ref)
    && (row.environment == null || row.environment === workspace.environmentRef);
  const exact = (row: { application_ref: string; environment?: string | null }) =>
    matches(row) && row.environment === workspace.environmentRef;
  if (!data.assets.items.every(row => matches(row) && (!row.instance || matches(row.instance))
      && (!row.authority_scope_ref || row.authority_scope_ref === workspace.safeRef)
      && (!row.canonical_application_ref || row.canonical_application_ref === workspace.applicationRef))
    || !data.finops.items.every(exact) || !data.finops.budgets.every(matches)
    || !data.access.grants.every(matches) || !data.access.routes.every(matches) || !data.attention.items.every(matches)
    || !data.runtime_infrastructure.every(row => exact(row) && row.scope_ref === workspace.safeRef)
    || !(data.consumer_operations ?? []).every(evidence => evidence.application_ref === workspace.authorityApplicationRef
      && evidence.environment === workspace.environmentRef && [...evidence.metrics, ...evidence.health].every(row =>
        row.application_ref === workspace.authorityApplicationRef && row.canonical_application_ref === workspace.applicationRef
        && row.environment === workspace.environmentRef && row.authority_scope_ref === workspace.safeRef)))
    throw new Error("Dashboard evidence contains foreign workspace records. Ask its adapter owner to correct the response.");
  return data;
}
export function checkWorkspaceOperations(data: OperationsDashboard, workspace: DashboardWorkspace) {
  checkedFleetInventory(data.fleet);
  if (!data.groups.flatMap(group => group.instances).every(row =>
    [workspace.applicationRef, workspace.authorityApplicationRef].includes(row.application_ref)
    && (row.environment == null || row.environment === workspace.environmentRef))
    || !data.fleet.every(row => row.application_ref === workspace.applicationRef && row.environment === workspace.environmentRef))
    throw new Error("Fleet evidence contains foreign workspace records. Refresh this use case.");
  return data;
}
export function resourceViewKey(instance: ResourceInstance, workspace: DashboardWorkspace) {
  return JSON.stringify([workspace.safeRef, instance.resource_ref]);
}
