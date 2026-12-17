// Dashboard charts over enterprise insights: overview, FinOps and runtime modes with the dataviz palette.
import { useMemo, useState } from "react";
import { Alert, Badge, BarChart, Box, Container, ExpandableSection, FormField, Header, Select, SpaceBetween, Table, Tabs } from "@cloudscape-design/components";
import type { EnterpriseInsights, OperationsDashboard } from "./contracts.generated";
import { Empty, Ref, useNow } from "./ui";
import { financialClass, financialClassDescription } from "./enterpriseInsightsModel";
import { consumerHealthView, consumerMetricCharts, dailyCostCharts, runtimeMetricCharts, type ChartExclusion, type ConsumerMetricSeries, type MetricSeries } from "./dashboardChartsModel";
import "./DashboardCharts.css";

// dataviz categorical slots 1 to 8 in fixed order (validated light; plane colours stay navigation cues, not data).
// Slots 3 to 5 sit below 3:1 on white, so every chart keeps its table view.
// shortcut: a 9th series reuses slot 1; fold extras into "Other" if a chart ever carries more than 8.
const colors = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
const time = (value: string) => new Date(value).toISOString().replace("T", " ").replace(".000Z", " UTC");
const chartStrings = {
  filterLabel: "Visible series", filterPlaceholder: "Select a series", filterSelectedAriaLabel: "selected",
  legendAriaLabel: "Measured series", detailPopoverDismissAriaLabel: "Close chart details",
  chartAriaRoleDescription: "interactive chart", xAxisAriaRoleDescription: "time axis", yAxisAriaRoleDescription: "value axis",
};
function Exclusions({ items }: { items: ChartExclusion[] }) {
  return items.length ? <ExpandableSection headerText={`Evidence outside this chart (${items.length})`}>
    <div className="dashboard-chart-table dashboard-chart-table-excluded">
    <Table items={items} wrapLines ariaLabels={{ tableLabel: "Excluded chart evidence" }} columnDefinitions={[
      { id: "reference", header: "Evidence", minWidth: 250, width: 250, cell: item => <Ref value={item.reference} /> },
      { id: "reason", header: "Why it is not plotted", minWidth: 420, cell: item => item.reason },
    ]} />
    </div>
  </ExpandableSection> : null;
}
function EmptyChart({ children }: { children: string }) {
  return <Box padding="l" color="text-body-secondary">{children}</Box>;
}
function CostTrend({ insights, now, labels, loading }: { insights: EnterpriseInsights[]; now: number; labels: Record<string, string>; loading: boolean }) {
  const model = useMemo(() => dailyCostCharts(insights, now, labels), [insights, now, labels]);
  const [selectedKey, setSelectedKey] = useState("");
  const selected = model.groups.find(group => group.key === selectedKey) ?? model.groups[0];
  const dates = [...new Set(selected?.series.flatMap(series => series.points.map(point => point.day)) ?? [])].sort();
  const rows = selected?.series.flatMap(series => series.points.map(point => ({ ...point, workspace: series.label }))) ?? [];
  const historicalCount = rows.reduce((count, row) => count + row.evidence.filter(item => item.freshness === "historical").length, 0);
  const costLabel = (group: NonNullable<typeof selected>) => `${financialClass(group.kind)} · ${group.currency}`
    + (group.billingClass ? ` · ${group.billingClass}` : "") + (group.evidenceClass ? ` · ${group.evidenceClass}` : "");
  const series = selected?.series.map((item, index) => ({
    title: item.label, type: "bar" as const, color: colors[index % colors.length],
    data: item.points.filter(point => point.plotAmount !== null).map(point => ({ x: point.day, y: point.plotAmount! })),
    valueFormatter: (_value: number, day: string) => {
      const point = item.points.find(point => point.day === day);
      return `${point?.exactAmount ?? "No amount observed"} ${selected.currency}`
        + (point?.evidence.some(row => row.freshness === "historical") ? " · includes historical observations" : "");
    },
  })).filter(item => item.data.length) ?? [];
  return <Container header={<Header variant="h2" description="UTC-day amounts from distinct owner-ledger events. Calculated usage, reservations and reconciled billing stay separate; missing days are not reported as zero.">Cost over days</Header>}>
    <SpaceBetween size="m">
      {selected && <Alert type="info">{financialClassDescription(selected.kind)}</Alert>}
      {insights.some(item => item.finops.truncated) && <Alert type="info">At least one cost query is bounded. This chart shows returned events; it is not a complete daily invoice or account total.</Alert>}
      {!!historicalCount && <Alert type="info"><Badge color="grey">Historical</Badge>{" "}{historicalCount} retained observations have expired or stale freshness. Their original amounts remain recorded history; they do not establish current spend, budget, health or admission.</Alert>}
      <FormField label="Cost class and currency"><Select ariaLabel="Chart cost class and currency"
        selectedOption={selected ? { value: selected.key, label: costLabel(selected) } : null}
        options={model.groups.map(group => ({ value: group.key, label: costLabel(group) }))}
        onChange={({ detail }) => setSelectedKey(detail.selectedOption.value!)} disabled={!model.groups.length}
        placeholder="No additive daily cost evidence" /></FormField>
      <BarChart<string> ariaLabel="Cost over days" ariaDescription="Separate use-case amounts for the selected accounting class and currency; exact values and provenance appear in the table."
        series={series} xDomain={dates} xScaleType="categorical" xTitle="UTC day" yTitle={selected?.currency ?? "Recorded amount"}
        height={260} hideFilter statusType={loading ? "loading" : "finished"} loadingText="Loading authorized cost observations"
        i18nStrings={chartStrings} yTickFormatter={value => value.toLocaleString("en", { maximumSignificantDigits: 6 })}
        empty={<EmptyChart>{rows.length
          ? "Exact daily amounts are available in the table. Their precision exceeds the chart number representation, so they are not rounded into plotted costs."
          : "No additive daily cost observations are available. Connect an approved FinOps ledger with event identity, attribution and dated usage. Missing cost evidence is not zero."}</EmptyChart>}
        noMatch={<EmptyChart>No daily observations match the chart selection.</EmptyChart>} />
      {!!rows.length && <ExpandableSection headerText="Exact daily amounts and source observations">
        <div className="dashboard-chart-table dashboard-chart-table-cost">
        <Table items={rows} wrapLines ariaLabels={{ tableLabel: "Exact daily cost observations" }} columnDefinitions={[
          { id: "workspace", header: "Use case / environment", minWidth: 170, width: 170, cell: item => item.workspace },
          { id: "day", header: "UTC day", minWidth: 130, width: 130, cell: item => item.day },
          { id: "amount", header: "Exact recorded amount", minWidth: 180, width: 180, cell: item => <>{item.exactAmount} {selected?.currency}{item.plotAmount === null && <small className="dashboard-chart-note">Table only: exceeds accurate chart number precision</small>}</> },
          { id: "coverage", header: "Coverage", minWidth: 130, width: 130, cell: item => item.coverage.join(", ") },
          { id: "source", header: "Source / event observations and freshness", minWidth: 360, cell: item => <>{item.sources.map(source => <Ref key={source} value={source} />)}
            {item.observations.map(ref => <Ref key={ref} value={ref} />)}
            <Badge color={item.evidence.some(row => row.freshness === "historical") ? "grey" : "blue"}>
              {item.evidence.some(row => row.freshness === "historical") ? "Historical" : "Current freshness"}</Badge>
          </> },
        ]} />
        </div>
      </ExpandableSection>}
      {!!rows.length && <ExpandableSection headerText="Observation freshness and provenance">
        <div className="dashboard-chart-table dashboard-chart-table-runtime">
          <Table items={rows.flatMap(row => row.evidence.map(evidence => ({ ...evidence, workspace: row.workspace, day: row.day })))}
            wrapLines ariaLabels={{ tableLabel: "Cost observation freshness" }} columnDefinitions={[
              { id: "workspace", header: "Use case / UTC day", minWidth: 200, cell: row => <>{row.workspace}<small className="dashboard-chart-note">{row.day}</small></> },
              { id: "freshness", header: "Freshness / source status", minWidth: 160, cell: row => <><Badge color={row.freshness === "historical" ? "grey" : "blue"}>{row.freshness === "historical" ? "Historical" : "Current freshness"}</Badge><small className="dashboard-chart-note">{row.status}</small></> },
              { id: "dates", header: "Observed / valid until (UTC)", minWidth: 280, cell: row => <>{time(row.observedAt)}<small className="dashboard-chart-note">{time(row.expiresAt)}</small></> },
              { id: "class", header: "Billing / evidence class", minWidth: 220, cell: row => <>{row.billingClass ?? "Not recorded"}<small className="dashboard-chart-note">{row.evidenceClass ?? "Not recorded"}</small></> },
              { id: "source", header: "Source / observation", minWidth: 320, cell: row => <><Ref value={row.source} /><Ref value={row.reference} /></> },
            ]} />
        </div>
      </ExpandableSection>}
      <Exclusions items={model.excluded} />
    </SpaceBetween>
  </Container>;
}
const metricLabels: Record<MetricSeries["metric"], { tab: string; heading: string; description: string }> = {
  invocations: { tab: "Invocations", heading: "Invocations over time", description: "Recorded provider invocation counts per measured period. These are provider populations, not a count of verified end-user requests." },
  errors: { tab: "Errors", heading: "Errors over time", description: "Recorded provider error counts per measured period. Each runtime binding and provider population stays separate." },
  duration: { tab: "Latency", heading: "Latency over time", description: "Provider p95 duration for each measured period. Period percentiles are never added or presented as an end-to-end application percentile." },
};
function RuntimeTrend({ insights, now, labels, loading }: { insights: EnterpriseInsights[]; now: number; labels: Record<string, string>; loading: boolean }) {
  const model = useMemo(() => runtimeMetricCharts(insights, now, labels), [insights, now, labels]);
  const [metric, setMetric] = useState<MetricSeries["metric"]>("invocations"), [bindingKey, setBindingKey] = useState("");
  const available = model.series.filter(series => series.metric === metric);
  const selected = available.find(series => series.key === bindingKey) ?? available[0], title = metricLabels[metric];
  const points = selected?.points ?? [], domain = points.map(point => point.timestamp);
  const series = selected ? [{
    type: "bar" as const, title: selected.label, color: colors[0],
    data: points.map(point => ({ x: point.timestamp, y: point.value })),
    valueFormatter: (value: number) => `${value} ${selected.unit}`,
  }] : [];
  return <Container header={<Header variant="h2" description={title.description}>{title.heading}</Header>}>
    <SpaceBetween size="m">
      <Tabs activeTabId={metric} onChange={({ detail }) => { setMetric(detail.activeTabId as MetricSeries["metric"]); setBindingKey(""); }}
        tabs={Object.entries(metricLabels).map(([id, value]) => ({ id, label: value.tab }))}
        i18nStrings={{ scrollLeftAriaLabel: "Show previous runtime metrics", scrollRightAriaLabel: "Show next runtime metrics" }} />
      <FormField label="Runtime population"><Select ariaLabel="Chart runtime population"
        selectedOption={selected ? { value: selected.key, label: selected.label } : null}
        options={available.map(item => ({ value: item.key, label: item.label, description: `${item.provider} · ${item.periodSeconds}s · ${item.source} · ${item.nativeRevisionRef ?? "No native revision recorded"}` }))}
        onChange={({ detail }) => setBindingKey(detail.selectedOption.value!)}
        disabled={!available.length} placeholder="No measured runtime population" /></FormField>
      <BarChart<string> ariaLabel={title.heading} ariaDescription="Only measured provider periods appear. Gaps are left unconnected; exact periods and provenance appear in the table."
        series={series} xDomain={domain} xScaleType="categorical" xTitle="Measured period start (UTC)" yTitle={selected?.unit ?? (metric === "duration" ? "Milliseconds" : "Count")}
        yDomain={points.length ? [0, Math.max(1, ...points.map(point => point.value))] : undefined}
        height={260} hideFilter hideLegend statusType={loading ? "loading" : "finished"} loadingText="Loading authorized runtime measurements"
        xTickFormatter={value => value.slice(5, 16).replace("T", " ")} i18nStrings={chartStrings}
        empty={<EmptyChart>No current provider measurements are available for this metric. Connect an approved runtime observation adapter; catalogue registration and infrastructure readiness do not establish request traffic.</EmptyChart>}
        noMatch={<EmptyChart>No measured periods match this runtime selection.</EmptyChart>} />
      {selected && <><Box color="text-body-secondary">Measured every {selected.periodSeconds}s · {selected.statistic} {selected.unit}. Gaps stay unconnected and are not zero-filled. Source: <Ref value={selected.source} /></Box>
        <ExpandableSection headerText={`Measured periods and provenance (${points.length})`}>
          <div className="dashboard-chart-table dashboard-chart-table-runtime">
          <Table items={points} wrapLines ariaLabels={{ tableLabel: "Measured runtime periods" }} columnDefinitions={[
            { id: "time", header: "Period start (UTC)", minWidth: 200, width: 200, cell: item => time(item.timestamp) },
            { id: "value", header: `${selected.statistic} (${selected.unit})`, minWidth: 100, width: 100, cell: item => item.value },
            { id: "coverage", header: "Coverage", minWidth: 190, width: 190, cell: item => item.coverage },
            { id: "window", header: "Provider query window", minWidth: 360, width: 360, cell: item => `${time(item.windowStart)} – ${time(item.windowEnd)}` },
            { id: "source", header: "Source / observed at", minWidth: 270, cell: item => <><Ref value={item.source} /><small className="dashboard-chart-note">{time(item.observedAt)}</small></> },
          ]} />
          </div>
          <Box>Runtime binding: <Ref value={selected.bindingRef} /> · qualified revision: <Ref value={selected.nativeRevisionRef} /></Box>
        </ExpandableSection>
      </>}
      <Exclusions items={model.excluded} />
    </SpaceBetween>
  </Container>;
}

const consumerMetricLabels = { requests: "Requests", errors: "Application errors", duration: "Application latency", tokens: "Tokens" };
function ConsumerTrend({ insights, now, labels, loading }: { insights: EnterpriseInsights[]; now: number; labels: Record<string, string>; loading: boolean }) {
  const model = useMemo(() => consumerMetricCharts(insights, now, labels), [insights, now, labels]);
  const [metric, setMetric] = useState<ConsumerMetricSeries["metric"]>("requests"), [selection, setSelection] = useState("ordinary");
  const available = model.series.filter(row => row.metric === metric);
  const ordinary = available.filter(row => row.evidenceClass === "provider-live" && row.billingClass === "application-usage");
  const selected = selection === "ordinary" ? ordinary : available.filter(row => row.key === selection);
  const points = selected.flatMap(row => row.points);
  const domain = [...new Set(points.map(row => row.timestamp))].sort();
  // Discrete measured windows need visible bars even when a gap leaves one point.
  const series = selected.map((row, index) => ({
    type: "bar" as const, title: `${row.label} · ${row.periodSeconds}s · ${row.releaseRef ?? "unversioned"}`,
    color: colors[index % colors.length], data: row.points.map(point => ({ x: point.timestamp, y: point.value })),
    valueFormatter: (value: number) => `${value} ${row.unit}`,
  }));
  const unavailable = insights.filter(row => row.consumer_operation_status !== "available");
  const historicalCount = points.filter(row => row.freshness === "historical").length;
  return <Container header={<Header variant="h2" description="Recorded application windows, separated by use case, resource, release and source. Historical windows retain their original freshness; provider invocations and missing traffic are not counted as requests.">{consumerMetricLabels[metric]} over time</Header>}>
    <SpaceBetween size="m">
      <Tabs activeTabId={metric} onChange={({ detail }) => { setMetric(detail.activeTabId as ConsumerMetricSeries["metric"]); setSelection("ordinary"); }}
        tabs={Object.entries(consumerMetricLabels).map(([id, label]) => ({ id, label }))}
        i18nStrings={{ scrollLeftAriaLabel: "Show previous application metrics", scrollRightAriaLabel: "Show next application metrics" }} />
      <FormField label="Application traffic population"><Select ariaLabel="Chart application traffic population"
        selectedOption={selection === "ordinary" ? { value: "ordinary", label: "All selected use cases · recorded application traffic" }
          : available.find(row => row.key === selection) ? { value: selection, label: available.find(row => row.key === selection)!.label } : null}
        options={[{ value: "ordinary", label: "All selected use cases · recorded application traffic" }, ...available.map(row => ({ value: row.key,
          label: row.label, description: `${row.billingClass} · ${row.evidenceClass} · ${row.periodSeconds}s · ${row.releaseRef ?? "No release reference"}` }))]}
        onChange={({ detail }) => setSelection(detail.selectedOption.value!)} /></FormField>
      {selected.some(row => row.billingClass !== "application-usage" || row.evidenceClass !== "provider-live") && <Alert type="info">This selected population is controlled evidence or separate canary/platform traffic. It does not establish ordinary application traffic.</Alert>}
      {!!historicalCount && <Alert type="info"><Badge color="grey">Historical</Badge>{" "}{historicalCount} retained windows have expired or stale freshness. Their recorded traffic does not establish current activity, health or admission.</Alert>}
      {selected.some(row => row.truncated) && <Alert type="info">The approved query reached its read bound. Returned windows provide partial coverage.</Alert>}
      <BarChart<string> ariaLabel={`${consumerMetricLabels[metric]} over time`} series={series} xDomain={domain} xScaleType="categorical"
        xTitle="Application window start (UTC)" yTitle={metric === "duration" ? "p95 milliseconds per source window" : "Count per source window"}
        yDomain={points.length ? [0, Math.max(1, ...points.map(row => row.value))] : undefined} height={260} hideFilter
        statusType={loading ? "loading" : "finished"} loadingText="Loading authorized application measurements" i18nStrings={chartStrings}
        xTickFormatter={value => value.slice(5, 16).replace("T", " ")}
        empty={<EmptyChart>No retained approved application measurements match this population. Missing measurements are not zero traffic or healthy operation.</EmptyChart>}
        noMatch={<EmptyChart>No application windows match this selection.</EmptyChart>} />
      <ExpandableSection headerText={`Application windows and provenance (${points.length})`}>
        <div className="dashboard-chart-table dashboard-chart-table-runtime"><Table items={selected.flatMap(row => row.points.map(point => ({ ...point, population: row })))}
          wrapLines ariaLabels={{ tableLabel: "Measured application windows" }} columnDefinitions={[
            { id: "workspace", header: "Use case / resource", minWidth: 240, cell: row => <>{row.population.label}<small className="dashboard-chart-note">{row.population.billingClass} · {row.population.evidenceClass}</small></> },
            { id: "window", header: "Measured window (UTC)", minWidth: 360, cell: row => `${time(row.timestamp)} – ${time(row.windowEnd)}` },
            { id: "value", header: metric === "duration" ? "Source window p95 (ms)" : "Measured count", minWidth: 160, cell: row => row.exactValue },
            { id: "coverage", header: "Coverage / freshness", minWidth: 170, cell: row => <>{row.coverage}{" "}
              <Badge color={row.freshness === "historical" ? "grey" : "blue"}>{row.freshness === "historical" ? "Historical" : "Current freshness"}</Badge></> },
            { id: "source", header: "Source / release / evidence", minWidth: 320, cell: row => <><Ref value={row.population.source} /><Ref value={row.population.releaseRef} /><Ref value={row.reference} />
              <small className="dashboard-chart-note">Observed {time(row.observedAt)} · valid until {time(row.expiresAt)} · source status {row.status}</small></> },
          ]} empty={<Empty>No measured application windows are available.</Empty>} /></div>
      </ExpandableSection>
      {!!unavailable.length && <ExpandableSection headerText={`Application evidence availability (${unavailable.length})`}>
        <Table items={unavailable} ariaLabels={{ tableLabel: "Application observation availability" }} columnDefinitions={[
          { id: "workspace", header: "Use case / environment", cell: row => <>{labels[`${row.application_ref}|${row.environment}`] ?? row.application_ref}</> },
          { id: "status", header: "Observation access", cell: row => row.consumer_operation_status ?? "not-configured" },
        ]} />
      </ExpandableSection>}
      <Exclusions items={model.excluded} />
    </SpaceBetween>
  </Container>;
}
function ConsumerHealth({ insights, now, labels }: { insights: EnterpriseInsights[]; now: number; labels: Record<string, string> }) {
  const model = useMemo(() => consumerHealthView(insights, now, labels), [insights, now, labels]);
  return <Container header={<Header variant="h2" counter={`(${model.current.length} current)`}
    description="Latest explicit observations by resource, source and release. Stale, controlled and canary evidence stay separate; readiness and registration do not establish application health.">Application health</Header>}>
    <SpaceBetween size="m">
      <Box><Badge color="green">{model.healthy} healthy observations</Badge>{" "}<Badge color={model.attention ? "red" : "grey"}>{model.attention} need attention</Badge></Box>
      <div className="dashboard-chart-table dashboard-chart-table-runtime"><Table items={model.rows} wrapLines ariaLabels={{ tableLabel: "Application health observations" }}
        empty={<Empty>No explicit application health observations are available. Missing health evidence is not healthy.</Empty>} columnDefinitions={[
          { id: "workspace", header: "Use case / resource", minWidth: 240, cell: row => <>{row.label}<Ref value={row.resourceRef} /></> },
          { id: "health", header: "Reported health", minWidth: 180, cell: row => <Badge color={row.status !== "current" ? "grey" : row.reportedHealth === "healthy" ? "green" : row.reportedHealth === "unhealthy" ? "red" : "blue"}>{row.reportedHealth} · {row.status}</Badge> },
          { id: "reason", header: "Reason / evidence class", minWidth: 240, cell: row => <>{row.reasonCode}<small className="dashboard-chart-note">{row.billingClass} · {row.evidenceClass}{row.truncated ? " · partial query" : ""}</small></> },
          { id: "time", header: "Observed / valid until", minWidth: 220, cell: row => <>{time(row.observedAt)}<small className="dashboard-chart-note">{time(row.expiresAt)}</small></> },
          { id: "source", header: "Source / release / observation", minWidth: 240, cell: row => <><Ref value={row.source} /><Ref value={row.releaseRef} /><Ref value={row.reference} /></> },
        ]} /></div>
    </SpaceBetween>
  </Container>;
}

// Charts for the given insights in one mode; unknown values stay unknown.
export function DashboardCharts({ insights, mode = "overview", loading = false, workspaceLabels = {} }: {
  insights: EnterpriseInsights[];
  operations?: OperationsDashboard[];
  mode?: "overview" | "finops" | "runtime";
  loading?: boolean;
  workspaceLabels?: Record<string, string>;
}) {
  const now = useNow();
  return <div className={`dashboard-charts ${mode === "overview" ? "dashboard-charts-overview" : ""}`}>
    {mode !== "runtime" && <CostTrend insights={insights} now={now} labels={workspaceLabels} loading={loading} />}
    {mode !== "finops" && <ConsumerTrend insights={insights} now={now} labels={workspaceLabels} loading={loading} />}
    {mode !== "finops" && <ConsumerHealth insights={insights} now={now} labels={workspaceLabels} />}
    {mode !== "finops" && <RuntimeTrend insights={insights} now={now} labels={workspaceLabels} loading={loading} />}
    {!insights.length && !loading && <div className="dashboard-chart-note"><Empty>No authorized observations were returned for the selected use cases.</Empty></div>}
  </div>;
}
