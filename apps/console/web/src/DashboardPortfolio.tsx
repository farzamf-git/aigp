import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { Alert, Box, Button, FormField, Multiselect, SpaceBetween } from "@cloudscape-design/components";
import * as api from "./api";
import { UseCasesContext } from "./UseCases";
import { dashboardSelection, dashboardSelectionSearch, dashboardWorkspaceAllowed, dashboardWorkspaceLabel,
  dashboardWorkspaces, selectedDashboardWorkspaces, bookmarkedDashboardWorkspace, bookmarkedResourceInstances,
  checkWorkspaceInsights, checkWorkspaceOperations, type DashboardWorkspace } from "./dashboardPortfolioModel";
import { resourceDetailQuery } from "./resourceDetailQuery";
import "./DashboardPortfolio.css";
import { ScopeContext } from "./ui";

export type DashboardSnapshot = { workspace: DashboardWorkspace; insights?: api.EnterpriseInsights; operations?: api.OperationsDashboard };
export type InsightQuery = { data?: api.EnterpriseInsights; error: unknown; isLoading: boolean; refetch: () => unknown };
export const DashboardInsightsContext = createContext<InsightQuery | null>(null);

// Limit provider-facing reads while retaining all selected workspaces.
let slots = 4;
const readers: (() => void)[] = [];
async function limitedRead<T>(signal: AbortSignal, read: () => Promise<T>) {
  if (slots) slots--; else await new Promise<void>(resolve => readers.push(resolve));
  try { signal.throwIfAborted(); return await read(); }
  finally { const next = readers.shift(); if (next) next(); else slots++; }
}
export function useDashboardPortfolio(view: string | undefined) {
  const context = useContext(UseCasesContext), location = useLocation(), navigate = useNavigate(), queryClient = useQueryClient();
  const workspaces = useMemo(() => dashboardWorkspaces(context.scopes, context.principal), [context.scopes, context.principal]);
  const selection = dashboardSelection(location.search);
  const selected = selectedDashboardWorkspaces(workspaces, selection);
  const needsInsights = ["assets", "access", "fleet", "health", "finops", "models", "usecases"].includes(view ?? "");
  const needsOperations = ["fleet", "health", "finops", "models", "usecases"].includes(view ?? "");
  const identity = JSON.stringify([context.principal?.subject, context.principal?.actions, context.principal?.scope_refs, context.principal?.action_scope_refs]);
  const readable = (workspace: DashboardWorkspace) => (view === "access" ? ["control:read"] : ["fleet:read", "execute:read"])
    .some(action => dashboardWorkspaceAllowed(context.principal, workspace, action));
  const operationsReadable = (workspace: DashboardWorkspace) => ["fleet:read", "execute:read"]
    .some(action => dashboardWorkspaceAllowed(context.principal, workspace, action));
  const bookmarked = bookmarkedDashboardWorkspace(location.search, selected);
  const priorityEnabled = Boolean(bookmarked && (needsInsights && readable(bookmarked)
    || needsOperations && operationsReadable(bookmarked)));
  // The API has one admission slot. Finish an explicit owner's snapshot and
  // detail before enqueueing unrelated reads, which may be slow or unavailable.
  const priority = useQuery({
    queryKey: ["dashboard-bookmark", identity, bookmarked?.safeRef, location.search, needsInsights, needsOperations],
    queryFn: ({ signal }: { signal: AbortSignal }) => limitedRead(signal, async () => {
      if (!bookmarked) throw new Error("The bookmark has no exact authorized workspace.");
      const snapshot: DashboardSnapshot = { workspace: bookmarked };
      const errors: { source: "insights" | "operations"; error: unknown }[] = [];
      if (needsInsights && readable(bookmarked)) {
        try {
          snapshot.insights = checkWorkspaceInsights(await api.enterpriseInsights(
            bookmarked.authorityApplicationRef, bookmarked.environmentRef, signal), bookmarked);
        } catch (error) { signal.throwIfAborted(); errors.push({ source: "insights", error }); }
      }
      if (needsOperations && operationsReadable(bookmarked)) {
        try {
          snapshot.operations = checkWorkspaceOperations(await api.operationsDashboard(
            bookmarked.authorityApplicationRef, bookmarked.environmentRef, signal), bookmarked);
        } catch (error) { signal.throwIfAborted(); errors.push({ source: "operations", error }); }
      }
      for (const instance of bookmarkedResourceInstances(location.search, snapshot)) {
        signal.throwIfAborted();
        await queryClient.prefetchQuery(resourceDetailQuery(instance, bookmarked.authorityApplicationRef,
          bookmarked.environmentRef, true, identity, signal));
      }
      signal.throwIfAborted();
      return { ...snapshot, errors };
    }),
    enabled: priorityEnabled, retry: false, refetchInterval: 60_000,
  });
  const preferred = (workspace: DashboardWorkspace) => priorityEnabled && workspace === bookmarked;
  const backgroundReady = !priorityEnabled || priority.isFetched;
  const insightQueries = useQueries({ queries: selected.map(workspace => ({
    queryKey: ["dashboard-portfolio-insights", identity, workspace.safeRef, workspace.environmentRef],
    queryFn: ({ signal }: { signal: AbortSignal }) => limitedRead(signal, async () =>
      checkWorkspaceInsights(await api.enterpriseInsights(workspace.authorityApplicationRef, workspace.environmentRef, signal), workspace)),
    enabled: needsInsights && readable(workspace) && !preferred(workspace) && backgroundReady,
    retry: false, refetchInterval: 60_000,
  })) });
  const operationQueries = useQueries({ queries: selected.map(workspace => ({
    queryKey: ["dashboard-portfolio-operations", identity, workspace.safeRef, workspace.environmentRef],
    queryFn: ({ signal }: { signal: AbortSignal }) => limitedRead(signal, async () =>
      checkWorkspaceOperations(await api.operationsDashboard(workspace.authorityApplicationRef, workspace.environmentRef, signal), workspace)),
    enabled: needsOperations && operationsReadable(workspace) && !preferred(workspace) && backgroundReady,
    retry: false, refetchInterval: 60_000,
  })) });
  const snapshots: DashboardSnapshot[] = selected.map((workspace, index) => ({ workspace,
    insights: preferred(workspace) ? priority.error ? undefined : priority.data?.insights
      : needsInsights && readable(workspace) && !insightQueries[index].error ? insightQueries[index].data : undefined,
    operations: preferred(workspace) ? priority.error ? undefined : priority.data?.operations
      : needsOperations && operationsReadable(workspace) && !operationQueries[index].error ? operationQueries[index].data : undefined }));
  const insights = snapshots.flatMap(snapshot => snapshot.insights ? [snapshot.insights] : []);
  const operations = snapshots.flatMap(snapshot => snapshot.operations ? [snapshot.operations] : []);
  const errors = selected.flatMap((workspace, index) => preferred(workspace) ? [
    ...(priority.data?.errors.map(error => ({ workspace, ...error })) ?? []),
    ...(priority.error ? [{ workspace, error: priority.error, source: needsInsights ? "insights" as const : "operations" as const }] : []),
  ] : [
    ...(needsInsights && insightQueries[index].error ? [{ workspace, error: insightQueries[index].error, source: "insights" as const }] : []),
    ...(needsOperations && operationQueries[index].error ? [{ workspace, error: operationQueries[index].error, source: "operations" as const }] : []),
  ]);
  const isLoading = selected.some((workspace, index) =>
    preferred(workspace) ? priority.isPending : needsInsights && readable(workspace) && insightQueries[index].isPending ||
    needsOperations && operationsReadable(workspace) && operationQueries[index].isPending);
  const workspaceLabels = Object.fromEntries(workspaces.flatMap(workspace => [
    [`${workspace.applicationRef}|${workspace.environmentRef}`, dashboardWorkspaceLabel(workspace)],
    [`${workspace.authorityApplicationRef}|${workspace.environmentRef}`, dashboardWorkspaceLabel(workspace)],
    [`${workspace.applicationRef}|`, workspace.label],
    [`${workspace.authorityApplicationRef}|`, workspace.label],
    [workspace.safeRef, dashboardWorkspaceLabel(workspace)],
  ]));
  const ownerFor = (instance: api.ResourceInstance) => {
    const exact = snapshots.filter(snapshot => snapshot.operations?.groups.some(group => group.instances.includes(instance))
      || snapshot.insights?.assets.items.some(asset => asset.instance === instance));
    if (exact.length === 1) return exact[0].workspace;
    const matches = selected.filter(workspace => [workspace.applicationRef, workspace.authorityApplicationRef].includes(instance.application_ref)
      && (!instance.environment || workspace.environmentRef === instance.environment));
    return matches.length === 1 ? matches[0] : undefined;
  };
  const refetch = async () => {
    if (priorityEnabled) await priority.refetch();
    return Promise.all([
      ...insightQueries.filter((_, index) => needsInsights && readable(selected[index]) && !preferred(selected[index])).map(query => query.refetch()),
      ...operationQueries.filter((_, index) => needsOperations && operationsReadable(selected[index]) && !preferred(selected[index])).map(query => query.refetch()),
    ]);
  };
  return { context, workspaces, selected, selection, snapshots, insights, operations, workspaceLabels, ownerFor, isLoading, errors, refetch, identity,
    setSelection: (mode: "all" | "selected", refs: string[]) => navigate({ pathname: location.pathname,
      search: dashboardSelectionSearch(location.search, { mode, refs }), hash: location.hash }) };
}
export function DashboardSelectionBar({ portfolio }: { portfolio: ReturnType<typeof useDashboardPortfolio> }) {
  return <section className="dashboard-portfolio-selection" aria-label="Dashboard use-case selection">
    <SpaceBetween size="m"><div className="dashboard-portfolio-heading">
      <div><strong>{portfolio.selection.mode === "all" ? "All authorized use cases" : "Selected use cases"}</strong>
        <Box color="text-body-secondary">{portfolio.selected.length} of {portfolio.workspaces.length} assigned workspaces · each retains its own access and evidence</Box></div>
      <Button variant={portfolio.selection.mode === "all" ? "primary" : "normal"} onClick={() => portfolio.setSelection("all", [])}>All use cases</Button>
    </div><FormField label="Use cases in these dashboards" description="Choose a subset, or use all. This filter applies to dashboards; workbench actions keep their selected workspace.">
      <Multiselect ariaLabel="Use cases in these dashboards" filteringType="auto" placeholder="Choose use cases"
        deselectAriaLabel={option => `Remove ${option.label ?? "use case"}`}
        options={portfolio.workspaces.map(workspace => ({ value: workspace.safeRef, label: workspace.label,
          description: `${workspace.environmentLabel} · ${workspace.securityDomainRef}` }))}
        selectedOptions={portfolio.selected.map(workspace => ({ value: workspace.safeRef, label: dashboardWorkspaceLabel(workspace) }))}
        onChange={({ detail }) => portfolio.setSelection("selected", detail.selectedOptions.flatMap(option => option.value ? [option.value] : []))}
        tokenLimit={3} />
    </FormField>
    {!portfolio.selected.length && <Alert type="info">Select one or more authorized use cases to load their dashboard evidence.</Alert>}
    {portfolio.errors.map(({ workspace, error, source }) => <Alert key={`${workspace.safeRef}:${source}`} type="error"
      action={<Button onClick={() => { void portfolio.refetch(); }}>Retry observations</Button>}>
      {dashboardWorkspaceLabel(workspace)} · {source}: {error instanceof Error ? error.message : "Evidence could not be loaded."}
      {" "}Unavailable observations are excluded; other recorded evidence can remain visible.
    </Alert>)}
    </SpaceBetween>
  </section>;
}
export function WorkspaceInsight({ snapshot, children, portfolio }: { snapshot: DashboardSnapshot; children: ReactNode; portfolio: ReturnType<typeof useDashboardPortfolio> }) {
  // Expand wildcard actions into checked capabilities; metadata visibility is not a grant.
  const availableActions = portfolio.context.principal?.actions.includes("*")
    ? ["fleet:read", "execute:read", "build:read", "control:read", "hitl:read", "retention:manage"]
    : portfolio.context.principal?.actions ?? [];
  const actions = new Set(availableActions.filter(action =>
    dashboardWorkspaceAllowed(portfolio.context.principal, snapshot.workspace, action)));
  return <DashboardInsightsContext.Provider value={{ data: snapshot.insights, error: null, isLoading: false, refetch: () => undefined }}>
    <ScopeContext.Provider value={{ ref: snapshot.workspace.safeRef, applicationRef: snapshot.workspace.applicationRef,
      authorityApplicationRef: snapshot.workspace.authorityApplicationRef, environmentRef: snapshot.workspace.environmentRef, actions }}>
      {children}
    </ScopeContext.Provider>
  </DashboardInsightsContext.Provider>;
}
