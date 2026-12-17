import { useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Alert, Badge, Box, Button, Container, ExpandableSection, FormField, Header, Input, Select, SpaceBetween, Table, Tabs } from "@cloudscape-design/components";
import { enterpriseInsights } from "./api";
import type { EnterpriseInsights, ResourceInstance, RuntimeInfrastructureEvidence } from "./contracts.generated";
import { Empty, ErrorMessage, Ref, Status, useNow, useScope } from "./ui";
import { recordedTime } from "./operationsModel";
import { IdentityDirectory } from "./ControlConfigurationWorkspace";
import { DashboardInsightsContext } from "./DashboardPortfolio";
import { UseCasesContext } from "./UseCases";
import { accountingWindowTime, assetRecordKind, currentEvidence, filterAssets, financialAmount, financialClass, financialClassDescription, label, safeAttentionPath, type Asset, type FinancialObservation } from "./enterpriseInsightsModel";
import { BudgetAmounts } from "./BudgetAmounts";
import { OwnerBadge, useValueOwner } from "./OwnerBadge";
import { ASSET_GROUPINGS, assetCatalogueView, assetRowKey, assetWorkspaceKey, assetWorkspaceLabel, groupAssets, visibleScopedEdges, type AssetGrouping } from "./assetGroupingModel";
import "./EnterpriseInsights.css";

function useInsights(enabled = true) {
  const scope = useScope();
  const portfolio = useContext(DashboardInsightsContext);
  const applicationRef = scope.authorityApplicationRef ?? scope.applicationRef;
  const fallback = useQuery({
    queryKey: ["enterprise-insights", applicationRef, scope.environmentRef],
    queryFn: () => enterpriseInsights(applicationRef, scope.environmentRef),
    enabled: enabled && portfolio === null && Boolean(applicationRef && scope.environmentRef),
    refetchInterval: enabled && portfolio === null ? 30_000 : false,
  });
  return portfolio ?? fallback;
}
function SelectFilter({ title, value, options, onChange }: { title: string; value: string; options: string[]; onChange: (value: string) => void }) {
  return <FormField label={title}><Select selectedOption={{ value, label: value ? label(value) : `All ${title.toLowerCase()}` }}
    options={[{ value: "", label: `All ${title.toLowerCase()}` }, ...options.map(item => ({ value: item, label: label(item) }))]}
    onChange={({ detail }) => onChange(detail.selectedOption.value ?? "")} /></FormField>;
}
function Snapshot({ source, children }: { source: string; children: ReactNode }) {
  const scope = useScope();
  return <div className="enterprise-evidence-strip"><strong>Selected workspace</strong><Ref value={scope.applicationRef} /><Ref value={scope.environmentRef} />
    <span>{children}</span><ExpandableSection headerText="Evidence source"><Ref value={source} /></ExpandableSection></div>;
}
function AssetState({ item }: { item: Asset }) {
  return <div className="enterprise-state-list">{[
    ["Registration", item.registration_status], ["Admission", item.admission_status],
    ["Deployment", item.deployment_status], ["Infrastructure", item.infrastructure_status],
    ["Health", item.observed_health === "unknown" ? "No health observation" : item.observed_health],
  ].map(([name, value]) => <span key={name}><small>{name}</small><Status value={value} /></span>)}</div>;
}
function AssetOrigin({ item }: { item: Asset }) {
  return <SpaceBetween size="xs">
    {item.ownership ? <><strong>{item.ownership.project}</strong><SpaceBetween size="xs" direction="horizontal">
      <Badge color={item.ownership.layer === "platform" ? "blue" : "grey"}>{label(item.ownership.layer)}</Badge>
      <Badge color={item.ownership.purpose === "operational" ? "green" : "grey"}>{label(item.ownership.purpose)}</Badge>
    </SpaceBetween></> : <Box color="text-body-secondary">No ownership record</Box>}
    <small className="operations-subtext">{label(assetRecordKind(item))}</small>
  </SpaceBetween>;
}

export function EnterpriseAssets({ renderInspector, insights, workspaceLabels = {}, loading, canResolveUnqualified }: {
  renderInspector: (instance: ResourceInstance) => ReactNode;
  insights?: EnterpriseInsights[];
  workspaceLabels?: Record<string, string>;
  loading?: boolean;
  canResolveUnqualified?: boolean;
}) {
  const query = useInsights(insights === undefined), location = useLocation(), navigate = useNavigate();
  const [search, setSearch] = useState(""), [type, setType] = useState(""), [owner, setOwner] = useState(""), [state, setState] = useState(""), [view, setView] = useState("inventory");
  const [project, setProject] = useState(""), [layer, setLayer] = useState(""), [purpose, setPurpose] = useState(""), [recordKind, setRecordKind] = useState("");
  const [grouping, setGrouping] = useState<AssetGrouping>("architecture"), [selectedGroup, setSelectedGroup] = useState("");
  const catalogue = useMemo(() => assetCatalogueView(insights ?? (query.data ? [query.data] : [])), [insights, query.data]);
  const items = catalogue.items;
  const matching = filterAssets(items, search, type, owner, state, { project, layer, purpose, recordKind });
  const groups = groupAssets(matching, grouping, workspaceLabels);
  const activeGroup = groups.find(group => group.key === selectedGroup);
  const filtered = activeGroup?.items ?? (selectedGroup ? [] : matching);
  const edges = visibleScopedEdges(catalogue.edges, filtered);
  const hasData = insights !== undefined || Boolean(query.data), isLoading = loading ?? (insights === undefined && query.isLoading);
  const canResolveRaw = canResolveUnqualified ?? (!isLoading && !query.error);
  const selectionParameters = new URLSearchParams(location.search);
  const selectedRef = selectionParameters.get("asset") ?? "", selectedWorkspace = selectionParameters.get("asset_workspace");
  const selectedMatches = items.filter(item => item.asset_ref === selectedRef
    && (!selectedWorkspace || assetWorkspaceKey(item) === selectedWorkspace));
  const selected = (selectedWorkspace || canResolveRaw) && selectedMatches.length === 1 && filtered.includes(selectedMatches[0])
    ? selectedMatches[0] : undefined;
  const portfolioKey = JSON.stringify((insights ?? (query.data ? [query.data] : [])).map(item => [item.application_ref, item.environment]).sort());
  useEffect(() => { setSelectedGroup(""); }, [portfolioKey]);
  const select = (item?: Asset) => {
    const parameters = new URLSearchParams(location.search);
    if (item) {
      parameters.set("asset", item.asset_ref);
      parameters.set("asset_workspace", assetWorkspaceKey(item));
    } else {
      parameters.delete("asset");
      parameters.delete("asset_workspace");
    }
    navigate({ pathname: location.pathname, search: parameters.toString(), hash: location.hash });
  };
  const options = (values: (string | null)[]) => [...new Set(values.filter((value): value is string => Boolean(value)))].sort();
  const clearFilters = () => { setSearch(""); setType(""); setOwner(""); setState(""); setProject(""); setLayer(""); setPurpose(""); setRecordKind(""); setSelectedGroup(""); };
  const exportFiltered = () => {
    const content = JSON.stringify({ schema_version: "aigp.enterprise-insights.v1", scope: "returned-authorized-inventory",
      grouping, selected_group: selectedGroup || null, assets: filtered, edges, sources: catalogue.sources }, null, 2);
    const url = URL.createObjectURL(new Blob([content], { type: "application/json" }));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = "aigp-authorized-assets.json"; anchor.click(); URL.revokeObjectURL(url);
  };
  return <SpaceBetween size="l">
    {insights === undefined && <ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />}
    {hasData && <div className="enterprise-evidence-strip"><strong>Authorized asset inventory</strong>
      <span>Counts cover returned records in the selected use cases. {catalogue.truncated ? "Inventory is bounded; more entries may exist." : ""}</span>
      <ExpandableSection headerText="Evidence sources">{catalogue.sources.map(source => <Ref key={source} value={source} />)}</ExpandableSection>
    </div>}
    {catalogue.conflicts > 0 && <Alert type="warning">{catalogue.conflicts} conflicting asset record{catalogue.conflicts === 1 ? "" : "s"} excluded. Refresh the affected workspace before inspecting its inventory.</Alert>}
    <Container header={<Header variant="h2" counter={hasData ? `(${filtered.length})` : undefined} description="Group platform services and use-case assets, then inspect an instance. Infrastructure configuration and live health remain separate evidence."
      actions={<SpaceBetween size="xs" direction="horizontal">
        <Button disabled={![search, type, owner, state, project, layer, purpose, recordKind, selectedGroup].some(Boolean)} onClick={clearFilters}>Clear filters</Button>
        <Button disabled={!hasData || !filtered.length} iconName="download" onClick={exportFiltered}>Export filtered inventory</Button>
      </SpaceBetween>}>Assets</Header>}>
      <SpaceBetween size="m">
        <div className="enterprise-asset-group-heading">
          <FormField label="Group assets by"><Select ariaLabel="Group assets by"
            selectedOption={ASSET_GROUPINGS.find(option => option.value === grouping)!} options={ASSET_GROUPINGS}
            onChange={({ detail }) => { setGrouping(detail.selectedOption.value as AssetGrouping); setSelectedGroup(""); }} /></FormField>
          <Button variant={!selectedGroup ? "primary" : "normal"} onClick={() => { setSelectedGroup(""); select(); }}>All groups ({matching.length})</Button>
        </div>
        <Box color="text-body-secondary">Group counts and bars describe the matching asset inventory. Choose a group to narrow the table and relationships.</Box>
        {groups.length > 0 && <div className="enterprise-asset-groups" role="group" aria-label="Asset groups">
          {groups.map(group => <button type="button" key={`${grouping}:${group.key}`} aria-pressed={selectedGroup === group.key}
            onClick={() => { setSelectedGroup(group.key); select(); }}>
            <span className="enterprise-asset-group-title"><strong>{group.label}</strong><span>{group.items.length} asset{group.items.length === 1 ? "" : "s"}</span></span>
            <small>{group.detail}</small>
            <span className="enterprise-asset-group-distribution" aria-hidden="true"><span style={{ width: `${matching.length ? group.items.length / matching.length * 100 : 0}%` }} /></span>
            <span className="enterprise-asset-group-purposes">{group.purposes.map(item => `${item.count} ${label(item.purpose)}`).join(" · ")}</span>
          </button>)}
        </div>}
        <div className="enterprise-insight-filters">
        <FormField label="Find an asset"><Input value={search} onChange={({ detail }) => setSearch(detail.value)} placeholder="Name, project, binding, owner or tag" /></FormField>
        <SelectFilter title="Types" value={type} options={options(items.map(item => item.asset_type))} onChange={setType} />
        <SelectFilter title="Owners" value={owner} options={options(items.map(item => item.owner_ref))} onChange={setOwner} />
        <SelectFilter title="States" value={state} options={options(items.flatMap(item => [item.registration_status, item.admission_status, item.deployment_status, item.infrastructure_status, item.observed_health]))} onChange={setState} />
        <SelectFilter title="Projects" value={project} options={options(items.map(item => item.ownership?.project ?? null))} onChange={setProject} />
        <SelectFilter title="Layers" value={layer} options={options(items.map(item => item.ownership?.layer ?? null))} onChange={setLayer} />
        <SelectFilter title="Purposes" value={purpose} options={options(items.map(item => item.ownership?.purpose ?? null))} onChange={setPurpose} />
        <SelectFilter title="Record kinds" value={recordKind} options={options(items.map(assetRecordKind))} onChange={setRecordKind} />
      </div><Tabs activeTabId={view} onChange={({ detail }) => setView(detail.activeTabId)} tabs={[
        { id: "inventory", label: "Inventory", content: <Table trackBy={assetRowKey} items={filtered} wrapLines loading={isLoading}
          empty={<Empty>{hasData && !isLoading ? "No authorized assets match this group and these filters. Clear a filter or choose All groups." : "Loading authorized asset inventory…"}</Empty>}
          columnDefinitions={[
            { id: "asset", header: "Asset", minWidth: 160, cell: item => <Button variant="inline-link" onClick={() => select(item)}>{item.label}</Button> },
            { id: "workspace", header: "Use case / environment", minWidth: 155, cell: item => <>{assetWorkspaceLabel(item, workspaceLabels)}<small className="operations-subtext">{item.environment ?? "Application-wide baseline"}</small></> },
            { id: "origin", header: "Project / purpose", minWidth: 190, cell: item => <AssetOrigin item={item} /> },
            { id: "type", header: "Type / group", minWidth: 135, cell: item => <><Badge color="blue">{label(item.asset_type)}</Badge><small className="operations-subtext">{label(item.group_id)}</small></> },
            { id: "owner", header: "Owner / version", minWidth: 155, cell: item => <>{item.owner_ref ?? "No owner recorded"}<small className="operations-subtext">{item.version ?? "No version recorded"}</small></> },
            { id: "status", header: "Separate evidence states", minWidth: 400, cell: item => <AssetState item={item} /> },
          ]} /> },
        { id: "relationships", label: "Relationships", content: <SpaceBetween size="m">
          <Box color="text-body-secondary">Only explicitly registered, authorized relationships appear. Lines do not assert observed traffic or inherited permissions.</Box>
          {!edges.length ? <Empty>No registered relationships join the filtered assets.</Empty> : <ol className="enterprise-relationships" aria-label="Authorized asset relationships">
            {edges.map(edge => <li key={`${edge.workspace_key}:${edge.edge_ref}`}><button type="button" onClick={() => select(filtered.find(item => assetRowKey(item) === edge.source_key))}>{filtered.find(item => assetRowKey(item) === edge.source_key)?.label}</button>
              <span className="enterprise-relationship-connector"><svg viewBox="0 0 80 16" aria-hidden="true"><path d="M1 8h72m-6-5 6 5-6 5" /></svg><small>{label(edge.relationship)}</small></span>
              <button type="button" onClick={() => select(filtered.find(item => assetRowKey(item) === edge.target_key))}>{filtered.find(item => assetRowKey(item) === edge.target_key)?.label}</button>
              <ExpandableSection headerText="Relationship evidence"><Ref value={edge.source} />{edge.evidence_refs.map(ref => <Ref value={ref} key={ref} />)}</ExpandableSection></li>)}
          </ol>}
        </SpaceBetween> },
      ]} i18nStrings={{ scrollLeftAriaLabel: "Show previous asset views", scrollRightAriaLabel: "Show next asset views" }} /></SpaceBetween>
    </Container>
    {selected && <Container header={<Header variant="h2" actions={<Button onClick={() => select()}>Close asset details</Button>}>{selected.label}</Header>}>
      <SpaceBetween size="m"><AssetOrigin item={selected} /><AssetState item={selected} /><dl className="operations-facts">
        <div><dt>Binding</dt><dd><Ref value={selected.binding_ref} /></dd></div><div><dt>Source</dt><dd><Ref value={selected.source} /></dd></div>
        <div><dt>Risk assessment</dt><dd>{selected.risk ? label(selected.risk) : "No attributed risk assessment recorded"}</dd></div>
        <div><dt>Environment</dt><dd>{selected.environment ?? "Application-wide baseline"}</dd></div>
        <div><dt>Use case</dt><dd>{assetWorkspaceLabel(selected, workspaceLabels)}</dd></div>
        {selected.provider_binding_ref && <div><dt>Approved provider binding</dt><dd><Ref value={selected.provider_binding_ref} /></dd></div>}
        {selected.ownership && <div><dt>Ownership source</dt><dd><Ref value={selected.ownership.source_ref} /></dd></div>}
      </dl>{selected.instance && renderInspector(selected.instance)}
        {selected.ownership && <ExpandableSection headerText="Recorded asset tags">{Object.keys(selected.ownership.tags).length
          ? <dl className="operations-facts">{Object.entries(selected.ownership.tags).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
          : <Box color="text-body-secondary">No asset tags were recorded by this owner.</Box>
        }</ExpandableSection>}
        <ExpandableSection headerText="Asset lineage and recorded configuration"><SpaceBetween size="s">{selected.lineage_refs.map(ref => <Ref value={ref} key={ref} />)}<pre>{JSON.stringify(selected, null, 2)}</pre></SpaceBetween></ExpandableSection>
      </SpaceBetween></Container>}
    {Boolean(selectedRef) && !selected && !isLoading && (insights !== undefined || !query.error) && <Alert type="info">{!selectedWorkspace && !canResolveRaw
      ? "Asset details need an exact workspace while some portfolio evidence is unavailable. Select an asset from its authorized workspace."
      : "This asset is unavailable in the selected use cases or hidden by your group and filters. Clear the filters or select an authorized asset."}</Alert>}
  </SpaceBetween>;
}

export function EnterpriseAccess() {
  const query = useInsights(), [tab, setTab] = useState("identities"), [search, setSearch] = useState("");
  const access = query.data?.access;
  const routes = access?.routes.filter(route => [route.route_ref, route.source_ref, route.target_ref, route.boundary_ref, route.authorization_action].filter(Boolean).join(" ").toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  return <SpaceBetween size="l"><ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />
    <Container header={<Header variant="h2" description="Console users, workload identities, delegated end users and downstream credentials have distinct authority.">Effective access & governed routes</Header>}>
      <SpaceBetween size="m">{access && <Alert type="info">{access.reason}</Alert>}
        {access?.status === "not-authorized" ? <Empty>Your current grants do not permit this control inventory. No identities, grants or routes were returned.</Empty> :
          <Tabs activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)} tabs={[
            { id: "identities", label: "Identity layers", content: <SpaceBetween size="m"><div className="enterprise-identity-layers">
              {access?.identity_layers.map(layer => <section key={layer.layer}><h3>{label(layer.layer)}</h3><Status value={layer.status} /><p>{layer.reason}</p>
                {layer.refs.map(ref => <Ref key={ref} value={ref} />)}<ExpandableSection headerText={`${label(layer.layer)} source`}><Ref value={layer.source} /></ExpandableSection></section>)}
              {!access?.identity_layers.length && <Empty>No authorized identity bindings have been recorded.</Empty>}
            </div>{access?.identity && <ExpandableSection headerText="Actual identity provider, clients, groups and users"><IdentityDirectory identity={access.identity} /></ExpandableSection>}</SpaceBetween> },
            { id: "grants", label: "Current grants", content: <Table items={access?.grants ?? []} wrapLines loading={query.isLoading} trackBy={item => `${item.action}:${item.application_ref}:${item.environment}`}
              empty={<Empty>No current scoped grants are available.</Empty>} columnDefinitions={[
                { id: "action", header: "Action", minWidth: 180, cell: item => <Ref value={item.action} /> },
                { id: "scope", header: "Scope", minWidth: 190, cell: item => <><Ref value={item.application_ref} /><Ref value={item.environment ?? "application-wide"} /></> },
                { id: "allowed", header: "Current principal", minWidth: 165, cell: item => item.allowed ? "Allowed in this scope" : "Not allowed" },
                { id: "source", header: "Authority source", minWidth: 170, cell: item => <Ref value={item.source} /> },
              ]} /> },
            { id: "routes", label: "Governed routes", content: <SpaceBetween size="m">
              <FormField label="Find a governed route"><Input value={search} onChange={({ detail }) => setSearch(detail.value)} placeholder="Entry, agent, boundary or action" /></FormField>
              <Box color="text-body-secondary">Configuration establishes intended boundaries. Live enforcement requires exact, current evidence; the graph is not an authorization simulator.</Box>
              {!routes.length ? <Empty>No governed routes match the selected scope and filter.</Empty> : <ol className="enterprise-route-list" aria-label="Configured governed routes">{routes.map(route => <li key={route.route_ref}>
                <div className="enterprise-route-path"><Ref value={route.source_ref} /><span className="enterprise-route-boundary">{route.boundary_ref ? <Ref value={route.boundary_ref} /> : "Boundary not recorded"}</span><Ref value={route.target_ref} /></div>
                <div className="enterprise-route-state"><Status value={route.enforcement_status} />{route.authorization_action && <Ref value={route.authorization_action} />}</div>
                <ExpandableSection headerText={`Inspect route ${route.route_ref}`}><SpaceBetween size="s"><Ref value={route.source} /><Ref value={route.configuration_digest} />{route.evidence_refs.map(ref => <Ref key={ref} value={ref} />)}</SpaceBetween></ExpandableSection>
              </li>)}</ol>}
            </SpaceBetween> },
          ]} i18nStrings={{ scrollLeftAriaLabel: "Show previous access views", scrollRightAriaLabel: "Show next access views" }} />}
      </SpaceBetween>
    </Container>
  </SpaceBetween>;
}

export function EnterpriseAttention() {
  const query = useInsights(), [severity, setSeverity] = useState(""), [category, setCategory] = useState("");
  const scope = useScope(), useCases = useContext(UseCasesContext);
  const nextPath = (value: string) => {
    const path = safeAttentionPath(value);
    if (!path.startsWith("/observability")) return path;
    const [pathname, search = ""] = path.split("?");
    const parameters = new URLSearchParams(search);
    parameters.set("application", scope.authorityApplicationRef ?? scope.applicationRef);
    parameters.set("environment", scope.environmentRef);
    return `${pathname}?${parameters.toString()}`;
  };
  const all = query.data?.attention.items ?? [], now = useNow();
  const items = all.filter(item => (!severity || item.severity === severity) && (!category || item.category === category));
  return <Container header={<Header variant="h2" counter={query.data ? `(${items.length})` : undefined} description="Source-backed exceptions for the selected use case. Missing telemetry and expired observations require attention.">Attention queue</Header>}>
    <SpaceBetween size="m"><ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />
      <div className="enterprise-insight-filters"><SelectFilter title="Severities" value={severity} options={[...new Set(all.map(item => item.severity))]} onChange={setSeverity} />
        <SelectFilter title="Categories" value={category} options={[...new Set(all.map(item => item.category))]} onChange={setCategory} /></div>
      <Table trackBy="attention_ref" items={items} wrapLines loading={query.isLoading} empty={<Empty>{query.data
        ? "No exceptions match this scope and filter. This does not establish full telemetry coverage."
        : query.isLoading ? "Loading scoped attention evidence…" : "No authorized attention evidence is available for this workspace."}</Empty>}
        columnDefinitions={[
          { id: "severity", header: "Priority", minWidth: 100, cell: item => <Badge color={item.severity === "critical" ? "red" : item.severity === "warning" ? "grey" : "blue"}>{label(item.severity)}</Badge> },
          { id: "reason", header: "Needs attention", minWidth: 220, cell: item => <><strong>{label(item.category)}</strong><p>{item.reason}</p></> },
          { id: "resource", header: "Affected binding", minWidth: 155, cell: item => <Ref value={item.resource_ref} /> },
          { id: "evidence", header: "Evidence", minWidth: 180, cell: item => <>{recordedTime(item.observed_at)}<small className="operations-subtext">{currentEvidence("recorded", item.expires_at, now)}</small><ExpandableSection headerText="Inspect attention source"><Ref value={item.source} /></ExpandableSection></> },
          { id: "next", header: "Next step", minWidth: 140, cell: item => <Link to={nextPath(item.next_path)}
            onClick={() => useCases.onSelect(scope.ref)}>Inspect {label(item.category)}</Link> },
        ]} />
    </SpaceBetween>
  </Container>;
}

export function EnterpriseInfrastructure() {
  const query = useInsights(), now = useNow(), [bindingRef, setBindingRef] = useState("");
  const observations: RuntimeInfrastructureEvidence[] = query.data?.runtime_infrastructure ?? [];
  const selected = observations.find(item => item.binding_ref === bindingRef);
  return <Container header={<Header variant="h2" counter={query.data ? `(${observations.length})` : undefined}
    description="Independent provider configuration and metrics. Infrastructure readiness does not verify an application's ordinary traffic or business outcome.">Runtime infrastructure</Header>}>
    <SpaceBetween size="m"><Table items={observations} trackBy="binding_ref" wrapLines loading={query.isLoading}
      empty={<Empty>No approved runtime infrastructure observation is available in this workspace.</Empty>}
      columnDefinitions={[
        { id: "binding", header: "Runtime binding", minWidth: 160, cell: item => <Button variant="inline-link" onClick={() => setBindingRef(item.binding_ref)}>{item.binding_ref}</Button> },
        { id: "status", header: "Infrastructure evidence", minWidth: 175, cell: item => <Status value={currentEvidence(item.infrastructure_status, item.expires_at, now)} /> },
        { id: "version", header: "Observed version", minWidth: 165, cell: item => item.configured_version ?? "No version observed" },
        { id: "metrics", header: "Provider metrics", minWidth: 135, cell: item => <Status value={item.metric_status} /> },
        { id: "traffic", header: "Ordinary application traffic", minWidth: 220, cell: () => "Not verified by infrastructure observation" },
      ]} />
      {selected && <SpaceBetween size="m"><Header variant="h3" actions={<Button onClick={() => setBindingRef("")}>Close infrastructure details</Button>}>{selected.binding_ref}</Header>
        <dl className="operations-facts"><div><dt>Provider / coverage</dt><dd>{selected.provider} · {label(selected.coverage)}</dd></div>
          <div><dt>Observed / valid until</dt><dd>{recordedTime(selected.observed_at)} / {recordedTime(selected.expires_at)}</dd></div>
          <div><dt>Source</dt><dd><Ref value={selected.source} /></dd></div><div><dt>Native revision</dt><dd><Ref value={selected.native_revision_ref} /></dd></div>
          <div><dt>Code hash</dt><dd><Ref value={selected.observed_code_sha256} /></dd></div><div><dt>Exact reviewed configuration</dt><dd><Ref value={selected.expected_configuration_digest} /></dd></div>
        </dl><Box>{label(selected.reason_code)}</Box>
        {selected.metrics.length ? selected.metrics.map(metric => <ExpandableSection key={`${metric.metric}:${metric.statistic}`} headerText={`${label(metric.metric)} · ${metric.statistic} · ${metric.unit}`}>
          <SpaceBetween size="m"><Box>{recordedTime(metric.window_start)} – {recordedTime(metric.window_end)} · {metric.period_seconds} seconds per period · {label(metric.coverage)}.</Box>
            <Box color="text-body-secondary">Each row is a native provider statistic for its own period. Missing points are not zero, and period p95 values are not recombined into a fleet percentile.</Box>
            <Table items={metric.values.map((value, index) => ({ value, time: metric.timestamps[index] }))} trackBy="time" wrapLines
              empty={<Empty>No metric points were returned for this approved window.</Empty>} columnDefinitions={[
                { id: "time", header: "Period", minWidth: 170, cell: item => recordedTime(item.time) }, { id: "value", header: `${metric.statistic} (${metric.unit})`, cell: item => item.value },
              ]} /><Ref value={metric.source} />
          </SpaceBetween></ExpandableSection>) : <Empty>No provider metric series was returned. Missing measurements do not establish zero errors or traffic.</Empty>}
        <ExpandableSection headerText="Infrastructure observation and lineage"><Ref value={selected.observation_digest} /><pre>{JSON.stringify(selected, null, 2)}</pre></ExpandableSection>
      </SpaceBetween>}
    </SpaceBetween>
  </Container>;
}

export function EnterpriseFinops() {
  const query = useInsights(), now = useNow(), [kind, setKind] = useState(""), [selectedRef, setSelectedRef] = useState("");
  const finops = query.data?.finops, budgetOwner = useValueOwner("budget-caps");
  const items = finops?.items.filter(item => !kind || item.kind === kind) ?? [];
  const selected = items.find(item => item.observation_ref === selectedRef);
  const detail = (item: FinancialObservation) => <dl className="operations-facts">
    <div><dt>Amount class</dt><dd>{financialClass(item.kind)}</dd></div><div><dt>How to read this amount</dt><dd>{financialClassDescription(item.kind)}</dd></div><div><dt>Recorded amount</dt><dd>{financialAmount(item.amount, item.currency)}</dd></div>
    <div><dt>Window</dt><dd>{recordedTime(item.window_start)} – {recordedTime(item.window_end)}</dd></div><div><dt>Coverage</dt><dd>{item.coverage}</dd></div>
    <div><dt>Source</dt><dd><Ref value={item.source} /></dd></div><div><dt>Observed / valid until</dt><dd>{recordedTime(item.observed_at)} / {recordedTime(item.expires_at)}</dd></div>
    <div><dt>Price version</dt><dd>{item.price_version ?? "No price version recorded"}</dd></div><div><dt>Release / trace</dt><dd><Ref value={item.release_ref} /><Ref value={item.trace_ref} /></dd></div>
  </dl>;
  return <SpaceBetween size="l"><ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />
    {finops && <Snapshot source={finops.source}>{finops.reason}</Snapshot>}
    <Container header={<Header variant="h2" description="Reservations, priced usage, shared infrastructure and settled billing are different accounting classes. They are never added into a misleading total.">Spend evidence</Header>}>
      <SpaceBetween size="m"><div className="enterprise-financial-classes">{finops?.categories.map((category, index) => <section key={`${category.kind}:${category.currency}:${index}`}>
        <h3>{financialClass(category.kind)}</h3><strong>{financialAmount(category.amount, category.currency)}</strong><Status value={category.status} />
        <p>{financialClassDescription(category.kind)}</p><p>{category.reason}</p><small>{category.observation_count} observations in this authorized category</small>
      </section>)}</div><SelectFilter title="Accounting classes" value={kind} options={[...new Set(finops?.items.map(item => item.kind) ?? [])]} onChange={value => { setKind(value); setSelectedRef(""); }} />
      <div className="enterprise-financial-table" role="region" aria-label="Recorded cost observations" tabIndex={0}><Table items={items} trackBy="observation_ref" wrapLines loading={query.isLoading} empty={<Empty>No current cost observations are registered. Connect an approved FinOps ledger or billing adapter; missing cost evidence is not zero.</Empty>}
        columnDefinitions={[
          { id: "resource", header: "Resource / class", minWidth: 150, cell: item => <><Button variant="inline-link" onClick={() => setSelectedRef(item.observation_ref)}>{item.resource_ref}</Button><small className="operations-subtext">{financialClass(item.kind)}</small></> },
          { id: "amount", header: "Recorded amount", minWidth: 155, cell: item => financialAmount(item.amount, item.currency) },
          { id: "coverage", header: "Coverage / freshness", minWidth: 150, cell: item => <>{item.coverage}<small className="operations-subtext">{currentEvidence(item.status, item.expires_at, now)}</small></> },
          { id: "window", header: "Window", minWidth: 235, cell: item => <>{recordedTime(item.window_start)} – {recordedTime(item.window_end)}</> },
        ]} /></div>
      {selected && <ExpandableSection defaultExpanded headerText={`Cost provenance ${selected.observation_ref}`}>{detail(selected)}</ExpandableSection>}
      </SpaceBetween>
    </Container>
    <Container header={<Header variant="h2" description="Budget constraints can overlap the same spending across scopes and periods. Their balances are not added together. Only owner-supported actions are reported." actions={<OwnerBadge owner={budgetOwner} />}>Budgets and enforcement</Header>}>
      <div className="enterprise-financial-table" role="region" aria-label="Budget enforcement evidence" tabIndex={0}><Table items={finops?.budgets ?? []} trackBy="budget_ref" wrapLines loading={query.isLoading} empty={<Empty>No approved scoped budget binding is available.</Empty>} columnDefinitions={[
        { id: "scope", header: "Budget", minWidth: 150, cell: item => <><Ref value={item.budget_ref} /><small className="operations-subtext">{label(item.scope)} · {label(item.period)}</small></> },
        { id: "amount", header: "Budget balances", minWidth: 260, cell: item => <BudgetAmounts budget={item} /> },
        { id: "action", header: "Breach action", minWidth: 220, cell: item => <>{item.configured_action ? label(item.configured_action) : "No action configured"}<small className="operations-subtext">{item.supported_actions.length ? `Supported: ${item.supported_actions.map(label).join(", ")}` : "No supported runtime action verified"}</small></> },
        { id: "state", header: "Evidence", minWidth: 180, cell: item => <><Status value={currentEvidence(item.status, item.expires_at, now)} /><p>{item.reason}</p><ExpandableSection headerText="Budget source"><Ref value={item.source} /><Box>Observed {recordedTime(item.observed_at)}</Box><Box>Fresh until {recordedTime(item.expires_at)}</Box>
          {item.ledger_ref && <><Box>Owner ledger</Box><Ref value={item.ledger_ref} /></>}
          {item.window_start && item.window_end && <Box>Accounting window {accountingWindowTime(item.window_start)} to {accountingWindowTime(item.window_end)}</Box>}
          {item.evidence_class && <Box>Evidence: {label(item.evidence_class)}</Box>}
          {item.billing_class && <Box>Traffic: {label(item.billing_class)}</Box>}
          {item.release_ref && <Ref value={item.release_ref} />}
          {item.counter_ref && <><Ref value={item.counter_ref} /><Box>Counter version {item.counter_version}</Box></>}
          {(item.evidence_refs ?? []).map(ref => <Ref key={ref} value={ref} />)}
        </ExpandableSection></> },
      ]} /></div>
    </Container>
  </SpaceBetween>;
}
