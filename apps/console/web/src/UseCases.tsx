import { createContext, useContext, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { Alert, Badge, Button, ExpandableSection, FormField, Header, Input, Select, SpaceBetween } from "@cloudscape-design/components";
import * as api from "./api";
import { Empty, ErrorMessage, Ref, useNow, usePermission, useScope } from "./ui";
import { certifiedSetup, checkedFleetInventory, filterUseCases, useCasePortfolio, workspaceCounts, workspaceViewAllowed, type UseCaseFilter, type UseCaseGroup, type UseCaseWorkspace } from "./useCaseModel";
import { dashboardWorkspaceAllowed } from "./dashboardPortfolioModel";
import type { useDashboardPortfolio } from "./DashboardPortfolio";
import { deploymentObservation, recordedTime } from "./operationsModel";
import "./UseCases.css";

export const UseCasesContext = createContext<{
  scopes: api.ScopeRef[];
  selectedScopeRef: string;
  onSelect: (safeRef: string) => void;
  disabled: boolean;
  principal?: Awaited<ReturnType<typeof api.session>>;
}>({ scopes: [], selectedScopeRef: "", onSelect: () => undefined, disabled: true });

const STATES: { value: UseCaseFilter; label: string }[] = [
  { value: "all", label: "All assigned workspaces" },
  { value: "running", label: "Observed running" },
  { value: "attention", label: "Needs attention" },
  { value: "registered", label: "Registered deployments" },
  { value: "unobserved", label: "No runtime observation" },
];

type DashboardPortfolio = ReturnType<typeof useDashboardPortfolio>;

/** Each returned inventory stays attached to the exact descriptor that requested it. */
function scopedPortfolioGroups(portfolio: DashboardPortfolio) {
  const groups = new Map<string, UseCaseGroup>();
  for (const snapshot of portfolio.snapshots) {
    const descriptor = snapshot.workspace;
    const canObserve = ["fleet:read", "execute:read"].some(action =>
      dashboardWorkspaceAllowed(portfolio.context.principal, descriptor, action));
    const records = new Map<string, api.FleetDeployment>(), conflicts = new Set<string>();
    for (const row of canObserve ? snapshot.operations?.fleet ?? [] : []) {
      if (row.application_ref !== descriptor.applicationRef || row.environment !== descriptor.environmentRef) continue;
      const previous = records.get(row.deployment_ref);
      if (conflicts.has(row.deployment_ref)) continue;
      if (previous && JSON.stringify(previous) !== JSON.stringify(row)) {
        records.delete(row.deployment_ref);
        conflicts.add(row.deployment_ref);
      } else records.set(row.deployment_ref, row);
    }
    const workspace: UseCaseWorkspace = { ...descriptor, canObserve, deployments: [...records.values()],
      inventoryJoinStatus: conflicts.size ? "conflicting-records" : "resolved" };
    const key = JSON.stringify([workspace.securityDomainRef, workspace.applicationRef]);
    const group = groups.get(key) ?? { key, applicationRef: workspace.applicationRef,
      securityDomainRef: workspace.securityDomainRef, label: workspace.label, workspaces: [] };
    group.workspaces.push(workspace);
    groups.set(key, group);
  }
  return [...groups.values()];
}

export function UseCasesDashboard({ portfolio }: { portfolio?: DashboardPortfolio } = {}) {
  const context = useContext(UseCasesContext), scope = useScope(), navigate = useNavigate(), location = useLocation(), now = useNow();
  const operationalRead = usePermission("fleet:read") || usePermission("execute:read");
  const catalog = useCasePortfolio(context.scopes, [], context.principal);
  const selectedWorkspace = catalog.flatMap(group => group.workspaces).find(item => item.safeRef === context.selectedScopeRef);
  const canFetch = portfolio
    ? portfolio.selected.some(workspace => ["fleet:read", "execute:read"].some(action =>
      dashboardWorkspaceAllowed(context.principal, workspace, action)))
    : operationalRead && Boolean(selectedWorkspace?.canObserve);
  const query = useQuery({
    queryKey: ["use-case-portfolio", scope.applicationRef, scope.environmentRef, context.selectedScopeRef, context.principal?.subject, {
      actions: context.principal?.actions, scopes: context.principal?.scope_refs, grants: context.principal?.action_scope_refs,
    }],
    // This unscoped API returns every pair authorized by the same read action.
    // Global inventory coverage is still joined to unique server-owned workspaces.
    queryFn: () => api.fleet().then(checkedFleetInventory), enabled: !portfolio && canFetch,
    refetchInterval: !portfolio && canFetch ? 30_000 : false,
  });
  const available = portfolio ? portfolio.snapshots.some(snapshot => snapshot.operations
    && ["fleet:read", "execute:read"].some(action => dashboardWorkspaceAllowed(context.principal, snapshot.workspace, action)))
    : canFetch && query.data !== undefined && !query.error;
  const groups = portfolio ? scopedPortfolioGroups(portfolio)
    : useCasePortfolio(context.scopes, available ? query.data! : [], context.principal);
  const [search, setSearch] = useState(""), [environment, setEnvironment] = useState(""), [state, setState] = useState<UseCaseFilter>("all");
  const [inspectedRef, setInspectedRef] = useState("");
  const selectedPortfolioRefs = portfolio?.selected.map(workspace => workspace.safeRef).join("|");
  useEffect(() => { setInspectedRef(""); }, [context.selectedScopeRef, context.principal?.subject, selectedPortfolioRefs]);
  useEffect(() => { if (!canFetch) setState("all"); }, [canFetch]);
  const visible = filterUseCases(groups, search, environment, state, available, now);
  const inspected = visible.flatMap(group => group.workspaces).find(item => item.safeRef === inspectedRef);
  useEffect(() => { if (inspectedRef && !inspected) setInspectedRef(""); }, [inspectedRef, inspected]);
  const environments = [...new Set(groups.flatMap(group => group.workspaces.map(item => item.environmentRef)).filter(Boolean))];
  function openWorkspace(ref: string, route: string) {
    const workspace = groups.flatMap(group => group.workspaces).find(item => item.safeRef === ref);
    if (context.disabled || !workspace) return;
    setInspectedRef("");
    context.onSelect(ref);
    const destination = new URL(route, window.location.origin), query = new URLSearchParams(location.search);
    for (const field of ["resource", "resource_workspace", "asset", "asset_workspace", "review", "nomination", "service", "namespace", "queue", "workflow", "run", "system"])
      query.delete(field);
    query.delete("dashboard");
    query.set("application", workspace.safeRef);
    if (workspace.environmentRef) query.set("environment", workspace.environmentRef); else query.delete("environment");
    if (destination.pathname !== "/dashboard") {
      query.delete("portfolio"); query.delete("workspace");
    } else if (portfolio && destination.searchParams.get("dashboard") === "fleet") {
      query.set("portfolio", "selected"); query.delete("workspace"); query.append("workspace", workspace.safeRef);
    }
    for (const [field, value] of destination.searchParams) query.set(field, value);
    navigate({ pathname: destination.pathname, search: query.toString(), hash: location.hash });
  }
  const observations = (workspace: UseCaseWorkspace | undefined) => {
    if (!workspace?.canObserve) return "Runtime observations require read access";
    if (workspace.inventoryJoinStatus === "ambiguous") return "Deployment inventory ownership is ambiguous";
    if (workspace.inventoryJoinStatus === "conflicting-records") return "Deployment inventory contains conflicting records";
    if (portfolio) {
      if (portfolio.snapshots.find(item => item.workspace.safeRef === workspace.safeRef)?.operations) return "";
      if (portfolio.errors.some(item => item.workspace.safeRef === workspace.safeRef && item.source === "operations"))
        return "Deployment inventory unavailable";
      return portfolio.isLoading ? "Loading deployment inventory" : "No deployment inventory was returned for this workspace.";
    }
    return !canFetch ? workspace.safeRef === context.selectedScopeRef ? "Runtime observations require read access" : "Select workspace to load deployment inventory"
      : query.error ? "Deployment inventory unavailable" : !available ? "Loading deployment inventory" : "";
  };
  const viewAllowed = (workspace: UseCaseWorkspace, action: string, route: string) => {
    const descriptor = portfolio?.selected.find(item => item.safeRef === workspace.safeRef);
    return descriptor && (route.startsWith("/observability") || route === "/dashboard?dashboard=fleet")
      ? dashboardWorkspaceAllowed(context.principal, descriptor, action)
      : workspaceViewAllowed(context.principal, workspace, action);
  };
  const refresh = () => portfolio ? portfolio.refetch() : query.refetch();
  return <SpaceBetween size="l">
    <Header variant="h2" description="Applications stay separate by security domain. Inspect an environment before opening its workspace."
      actions={canFetch && <Button loading={portfolio?.isLoading ?? query.isFetching} onClick={() => { void refresh(); }}>Refresh use cases</Button>}>Use cases</Header>
    {!portfolio && canFetch && <ErrorMessage error={query.error} retry={() => { void refresh(); }} />}
    {!canFetch && (!portfolio || portfolio.selected.length > 0) && <Alert type="info">Assigned workspaces are visible. Runtime observations require read access in each application workspace.</Alert>}
    <div className="use-case-filters">
      <FormField label="Find a use case"><Input ariaLabel="Find a use case" value={search} onChange={({ detail }) => setSearch(detail.value)} placeholder="Application, owner, release or target" /></FormField>
      <FormField label="Environment"><Select ariaLabel="Use-case environment" selectedOption={{ value: environment, label: environment || "All environments" }}
        options={[{ value: "", label: "All environments" }, ...environments.map(value => ({ value, label: value }))]}
        onChange={({ detail }) => setEnvironment(detail.selectedOption.value!)} /></FormField>
      <FormField label="Observation"><Select ariaLabel="Use-case observation" selectedOption={STATES.find(item => item.value === state)!}
        options={STATES.map(item => ({ ...item, disabled: item.value !== "all" && !available }))}
        onChange={({ detail }) => setState(detail.selectedOption.value as UseCaseFilter)} /></FormField>
    </div>
    <div className={`use-case-layout ${inspected ? "has-inspector" : ""}`}>
      <section className="use-case-portfolio" aria-label="Assigned use cases">
        {!visible.length && <Empty>{groups.length ? "No assigned use cases match these filters."
          : portfolio && portfolio.workspaces.length ? "No use cases are selected. Choose use cases above or select All use cases."
          : "No application workspaces are assigned. Ask an administrator for application access."}</Empty>}
        {visible.map(group => <article className="use-case-card" key={group.key}>
          <div className="use-case-heading"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M3 8h10l3 4h13v15H3zM8 4h17v8M8 18h16M8 23h10" /></svg>
            <div><h3>{group.label}</h3><span>{group.securityDomainRef}</span></div><Badge color="blue">{group.workspaces.length} environment{group.workspaces.length === 1 ? "" : "s"}</Badge></div>
          <div className="use-case-environments">{group.workspaces.map(workspace => {
            const counts = workspaceCounts(workspace, now), unavailable = observations(workspace);
            return <div className="use-case-environment" key={workspace.safeRef} data-selected={workspace.safeRef === context.selectedScopeRef}>
              <div><strong>{workspace.environmentLabel}</strong>{workspace.safeRef === context.selectedScopeRef && <Badge color="blue">Current workspace</Badge>}
                {unavailable ? <span className="use-case-metadata-only">{unavailable}</span>
                  : <div className="use-case-signals"><span>{counts.registered} registered</span><span className="use-case-running">{counts.running} observed running</span>{counts.attention > 0 && <span className="use-case-attention">{counts.attention} need attention</span>}</div>}</div>
              <Button ariaLabel={`Inspect ${group.label} in ${workspace.environmentLabel}`} ariaExpanded={workspace.safeRef === inspectedRef}
                onClick={() => setInspectedRef(workspace.safeRef)}>Inspect</Button>
            </div>;
          })}</div>
        </article>)}
      </section>
      {inspected && <aside className="use-case-inspector" aria-label="Use-case details">
        <div className="use-case-inspector-heading"><div><h3>{inspected.label}</h3><span>{inspected.environmentLabel}</span></div>
          <Button ariaLabel="Close use-case details" onClick={() => setInspectedRef("")}>Close</Button></div>
        <dl className="operations-facts"><div><dt>Application</dt><dd>{inspected.applicationRef}</dd></div><div><dt>Security domain</dt><dd>{inspected.securityDomainRef}</dd></div>
          <div><dt>Environment</dt><dd>{inspected.environmentRef || "Environment unassigned"}</dd></div><div><dt>Workspace access</dt><dd>{inspected.safeRef}</dd></div></dl>
        <Button variant="primary" disabled={context.disabled} onClick={() => openWorkspace(inspected.safeRef, "/dashboard?dashboard=usecases")}>Select workspace</Button>
        <div className="use-case-links" aria-label="Authorized workspace views">{[
          { actions: ["control:read"], label: "Control", route: "/control" },
          { actions: ["build:read"], label: "Build", route: "/build" },
          { actions: ["execute:read"], label: "Execute", route: "/execute" },
          { actions: ["fleet:read", "execute:read"], label: "Fleet", route: "/dashboard?dashboard=fleet" },
          { actions: ["fleet:read", "execute:read"], label: "Observability", route: "/observability" },
        ].filter(view => view.actions.some(action => viewAllowed(inspected, action, view.route))).map(view =>
          <Button key={view.label} disabled={context.disabled} onClick={() => openWorkspace(inspected.safeRef, view.route)}>Open {view.label}</Button>)}</div>
        {observations(inspected) ? <p className="use-case-metadata-only">{observations(inspected)}</p> : <>
          {!inspected.deployments.length && <Empty>No registered deployments were returned for this exact application and environment.</Empty>}
          {inspected.deployments.map(row => {
            const setup = certifiedSetup(row);
            return <section className="use-case-deployment" key={row.deployment_ref}>
              <div className="use-case-deployment-heading"><strong>{setup?.use_case || row.system_ref}</strong><Badge color={row.deployment_status === "current" ? "blue" : "grey"}>{row.deployment_status}</Badge></div>
              <p>{deploymentObservation(row, now)}</p>
              <dl className="operations-facts">
                {[
                  ["Release", row.release_id], ["Accountable owner", setup?.owner_ref || "No certified accountable owner"],
                  ["Runtime owner", row.runtime_owner_ref || "No runtime owner observed"], ["Deployed by", row.deployed_by_ref],
                  ["SDK", setup?.sdk_ref || "No certified SDK selection"], ["Runtime", setup?.runtime_ref || "No certified runtime selection"],
                  ["Target", row.target_ref], ["Runtime source", row.runtime_source || "No runtime observation source"],
                  ["Observed", recordedTime(row.runtime_observed_at)], ["Valid until", row.runtime_expires_at ? recordedTime(row.runtime_expires_at) : "No runtime validity recorded"],
                ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
              </dl>
              <ExpandableSection headerText={`Deployment lineage ${row.deployment_ref}`}><div className="use-case-lineage">
                {[row.deployment_ref, row.candidate_ref, row.review_ref, row.source_revision, row.control_profile_ref,
                  row.runtime_observation_ref, ...row.lineage_refs, ...row.evidence_refs].filter(Boolean).map((ref, index) => <Ref key={`${ref}:${index}`} value={ref} />)}
              </div></ExpandableSection>
            </section>;
          })}
        </>}
      </aside>}
    </div>
  </SpaceBetween>;
}
