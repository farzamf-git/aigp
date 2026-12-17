// Platform view (Execute persona; route /observer): every use case the reader may see, with summary totals, trace and
// session links, platform logs, findings and the triage agent.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Box, Button, ColumnLayout, Container, FormField, Header, Input, Link, Select, SpaceBetween, Table, Textarea } from "@cloudscape-design/components";
import * as observer from "./observerApi";
import { Empty, ErrorMessage, Status, usePermission } from "./ui";
import { recordedTime } from "./operationsModel";

const SEVERITIES = ["critical", "warning", "info"] as const;
const all = { label: "All", value: "" };

function Links({ links }: { links: observer.NativeLink[] }) {
  return <SpaceBetween direction="horizontal" size="xs">{links.map(link =>
    <Link key={link.url} href={link.url} external>{link.label}</Link>)}</SpaceBetween>;
}

function Summary({ rows }: { rows: observer.PlatformRow[] }) {
  return <Container header={<Header variant="h2" description="Totals over the use cases shown. A use case without an observed value counts as unknown, never as zero.">Summary</Header>}>
    <ColumnLayout columns={4} variant="text-grid" minColumnWidth={160}>
      {([["Health", observer.healthText(rows)], ["Cost", observer.costTotalText(rows)], ["Traces", observer.traceCountText(rows)], ["Quality", observer.qualityText(rows)]] as const)
        .map(([label, value]) => <div key={label}><Box variant="awsui-key-label">{label}</Box><div>{value}</div></div>)}
    </ColumnLayout>
  </Container>;
}

function AgentSessions() {
  const [input, setInput] = useState(""), [sessionId, setSessionId] = useState("");
  const session = useQuery({ queryKey: ["conversation", sessionId], queryFn: () => observer.conversation(sessionId), enabled: Boolean(sessionId), retry: false });
  const hops = [...(session.data?.hops ?? [])].sort((a, b) => a.timestamp.localeCompare(b.timestamp));
  const valid = observer.SESSION_ID.test(input.trim());
  const runtime = hops.map(hop => observer.runtimeIdOf(hop.log_group)).find(Boolean) ?? null;
  const native = useQuery({ queryKey: ["session-link", runtime, session.data?.session_id], queryFn: () => observer.sessionLink(runtime!, session.data!.session_id),
    enabled: Boolean(runtime && session.data), retry: false });
  return <SpaceBetween size="s">
    <FormField label="Agent session" description="Every hop of one session in the last 24 hours: spans, Runtime, Gateway interceptor and invocations, in time order."
      errorText={input.trim() && !valid ? "A session ID has 1 to 128 letters, digits or hyphens." : undefined}>
      <SpaceBetween direction="horizontal" size="xs">
        <Input value={input} placeholder="Session ID" ariaLabel="Session ID" onChange={({ detail }) => setInput(detail.value)} />
        <Button disabled={!valid} loading={session.isFetching} onClick={() => { setSessionId(input.trim()); if (input.trim() === sessionId) void session.refetch(); }}>Open session</Button>
      </SpaceBetween>
    </FormField>
    <ErrorMessage error={session.error} />
    {session.data && <SpaceBetween size="xs">
      {native.data && <Button href={native.data.url} external>{native.data.label}</Button>}
      <ErrorMessage error={native.error} />
      <Box variant="small">Session {session.data.session_id} · cost {session.data.cost_usd === null ? "unknown" : `${session.data.cost_usd} USD`} · traces {session.data.trace_ids.length ? session.data.trace_ids.join(", ") : "none recorded"}</Box>
      <Table items={hops} trackBy={hop => `${hop.timestamp}:${hop.log_group}:${hop.name ?? ""}`} wrapLines ariaLabels={{ tableLabel: "Session hops" }}
        empty={<Empty>No hops are recorded for this session in the last 24 hours.</Empty>} columnDefinitions={[
          { id: "time", header: "Time", cell: hop => recordedTime(hop.timestamp) },
          { id: "source", header: "Source", cell: hop => hop.source },
          { id: "name", header: "Name", cell: hop => hop.name ?? "unnamed" },
          { id: "trace", header: "Trace", cell: hop => hop.trace_id ?? "none" },
          { id: "cost", header: "Cost", cell: hop => hop.cost_usd === null ? "unknown" : `${hop.cost_usd} USD` },
        ]} />
    </SpaceBetween>}
  </SpaceBetween>;
}

const WINDOWS = [1, 6, 24].map(hours => ({ label: `Last ${hours} hour${hours === 1 ? "" : "s"}`, value: String(hours) }));

function PlatformLogs({ useCase }: { useCase: string }) {
  const [hours, setHours] = useState("1"), [cursor, setCursor] = useState("");
  const logs = useQuery({ queryKey: ["platform-logs", hours, useCase, cursor], queryFn: () => observer.platformLogs({ hours: Number(hours), useCase, cursor }), retry: false });
  return <SpaceBetween size="s">
    <FormField label="Platform logs and traces" description="Gateway, Runtime, interceptor and invocation lines and spans of every use case you may see, or the use case selected above. Identifiers, status and timings only; prompts and payloads stay in CloudWatch.">
      <Select selectedOption={WINDOWS.find(item => item.value === hours) ?? WINDOWS[0]} options={WINDOWS} ariaLabel="Time window"
        onChange={({ detail }) => { setHours(detail.selectedOption.value ?? "1"); setCursor(""); }} />
    </FormField>
    <ErrorMessage error={logs.error} retry={() => { void logs.refetch(); }} />
    {logs.data?.truncated && <Alert type="info">The window holds more traces than one query reads. Pick a shorter window or one use case.</Alert>}
    <Table items={[...(logs.data?.events ?? [])]} loading={logs.isFetching} loadingText="Querying Logs Insights" wrapLines ariaLabels={{ tableLabel: "Platform log events" }}
      trackBy={item => `${item.timestamp}:${item.log_group}:${item.span_id ?? item.request_id ?? item.name ?? ""}`}
      empty={<Empty>No events in this window.</Empty>} columnDefinitions={[
        { id: "time", header: "Time", cell: item => recordedTime(item.timestamp) },
        { id: "source", header: "Source", cell: item => item.source },
        { id: "name", header: "Name", cell: item => item.name ?? "unnamed" },
        { id: "status", header: "Status", cell: item => [item.status, item.outcome].filter(Boolean).join(" · ") || "none recorded" },
        { id: "duration", header: "Duration", cell: item => item.duration_ms === null || item.duration_ms === undefined ? "unknown" : `${item.duration_ms} ms` },
        { id: "trace", header: "Trace", cell: item => item.trace_id ?? "none" },
      ]} />
    <SpaceBetween direction="horizontal" size="xs">
      <Button disabled={!cursor} onClick={() => setCursor("")}>First page</Button>
      <Button disabled={!logs.data?.next_cursor} onClick={() => setCursor(logs.data!.next_cursor!)}>Next page</Button>
    </SpaceBetween>
  </SpaceBetween>;
}

function Investigate({ application, onDraft }: { application: string; onDraft?: (text: string) => void }) {
  const [question, setQuestion] = useState("");
  const triage = useMutation({ mutationFn: () => observer.triage({ persona: "health", question, scope_ref: application }) });
  const proposal = triage.data;
  return <SpaceBetween size="s">
    <FormField label="Investigate with an agent" description="The Observability Triage agent reads this use case's signals and drafts a finding. It changes nothing; you review the draft before raising it.">
      <Textarea value={question} placeholder="What should the agent look into?" onChange={({ detail }) => setQuestion(detail.value)} />
    </FormField>
    <SpaceBetween direction="horizontal" size="xs">
      <Button disabled={!application || !question.trim()} loading={triage.isPending} onClick={() => triage.mutate()}>Investigate</Button>
      {!application && <Box variant="small">Select a use case first.</Box>}
    </SpaceBetween>
    <ErrorMessage error={triage.error} />
    {proposal && (proposal.status === "unavailable"
      ? <Alert type="warning" header="The triage agent is unavailable">{proposal.summary}</Alert>
      : <Alert type="info" header={proposal.summary} action={onDraft && <Button onClick={() => onDraft(proposal.answer ?? proposal.summary)}>Use as draft</Button>}>
        <SpaceBetween size="xs">
          {proposal.answer && <div>{proposal.answer}</div>}
          {proposal.recommendations.length > 0 && <ul aria-label="Recommendations">{proposal.recommendations.map(item => <li key={item}>{item}</li>)}</ul>}
          {proposal.cited_docs.length > 0 && <Box variant="small">Cited: {proposal.cited_docs.join(", ")}</Box>}
        </SpaceBetween>
      </Alert>)}
  </SpaceBetween>;
}

function FindingsPanel({ rows, canRaise }: { rows: observer.PlatformRow[]; canRaise: boolean }) {
  const client = useQueryClient();
  const findings = useQuery({ queryKey: ["observer-findings"], queryFn: observer.findings });
  const [application, setApplication] = useState(""), [severity, setSeverity] = useState<typeof SEVERITIES[number]>("warning");
  const [summary, setSummary] = useState(""), [trace, setTrace] = useState("");
  const mutation = useMutation({
    mutationFn: () => observer.raiseFinding({ application_ref: application, severity, summary, trace_ref: trace || null, resource_ref: null }),
    onSuccess: () => { setSummary(""); setTrace(""); void client.invalidateQueries({ queryKey: ["observer-findings"] }); },
  });
  return <Container header={<Header variant="h2" description="Findings go to the Platform Controller and the Executor. A finding is stored as a Console record and announced as an EventBridge event; raising one changes no platform state.">Findings</Header>}>
    <SpaceBetween size="l">
      <FormField label="Use case"><Select selectedOption={application ? { label: rows.find(row => row.application_ref === application)?.display_name ?? application, value: application } : null}
        placeholder="Select a use case" options={rows.map(row => ({ label: row.display_name, value: row.application_ref }))} onChange={({ detail }) => setApplication(detail.selectedOption.value ?? "")} /></FormField>
      <Investigate application={application} onDraft={canRaise ? setSummary : undefined} />
      {canRaise && <SpaceBetween size="s">
        <FormField label="Severity"><Select selectedOption={{ label: severity, value: severity }} options={SEVERITIES.map(value => ({ label: value, value }))}
          onChange={({ detail }) => setSeverity(detail.selectedOption.value as typeof SEVERITIES[number])} /></FormField>
        <FormField label="Summary"><Textarea value={summary} onChange={({ detail }) => setSummary(detail.value)} /></FormField>
        <FormField label="Trace (optional)" description="An X-Ray trace ID or a W3C traceparent."><Input value={trace} onChange={({ detail }) => setTrace(detail.value)} /></FormField>
        <ErrorMessage error={mutation.error} />
        {mutation.data && <Alert type="success">Finding {mutation.data.finding_ref} raised with event {mutation.data.event_ref}.</Alert>}
        <Box><Button variant="primary" disabled={!application || !summary.trim()} loading={mutation.isPending} onClick={() => mutation.mutate()}>Raise finding</Button></Box>
      </SpaceBetween>}
      <Table items={findings.data ?? []} trackBy="finding_ref" loading={findings.isLoading} ariaLabels={{ tableLabel: "Raised findings" }} empty={<Empty>No findings are recorded in your scope.</Empty>} columnDefinitions={[
        { id: "time", header: "Raised", cell: item => recordedTime(item.raised_at) },
        { id: "use", header: "Use case", cell: item => item.application_ref },
        { id: "severity", header: "Severity", cell: item => <Status value={item.severity} /> },
        { id: "summary", header: "Summary", cell: item => item.summary },
        { id: "event", header: "EventBridge event", cell: item => item.event_ref },
      ]} />
      <ErrorMessage error={findings.error} retry={() => { void findings.refetch(); }} />
    </SpaceBetween>
  </Container>;
}

// The platform view screen.
export function ObserverPlatform() {
  const [lob, setLob] = useState(""), [useCase, setUseCase] = useState(""), [trace, setTrace] = useState("");
  const view = useQuery({ queryKey: ["observer-platform", lob, useCase], queryFn: () => observer.platformView({ lob, useCase }), refetchInterval: 30_000 });
  const link = useMutation({ mutationFn: () => observer.traceLink(trace) });
  const canRaise = usePermission("findings:raise");
  const rows = view.data?.rows ?? [];
  return <div className="operations-surface"><SpaceBetween size="l">
    <Header variant="h1" description="Every use case you may see, filtered by line of business or use case. A summary here, then CloudWatch, X-Ray and AgentCore Observability for the detail.">Platform view</Header>
    <ErrorMessage error={view.error} retry={() => { void view.refetch(); }} />
    <SpaceBetween direction="horizontal" size="m">
      <FormField label="Line of business"><Select selectedOption={lob ? { label: lob, value: lob } : all}
        options={[all, ...(view.data?.lobs ?? []).map(value => ({ label: value, value }))]} onChange={({ detail }) => setLob(detail.selectedOption.value ?? "")} /></FormField>
      <FormField label="Use case"><Select selectedOption={useCase ? { label: useCase, value: useCase } : all}
        options={[all, ...rows.map(row => ({ label: row.display_name, value: row.application_ref }))]} onChange={({ detail }) => setUseCase(detail.selectedOption.value ?? "")} /></FormField>
    </SpaceBetween>
    {view.data && <Summary rows={rows} />}
    {view.data?.truncated && <Alert type="info">More use cases match. Narrow the filters to see them.</Alert>}
    <Table header={<Header variant="h2" counter={view.data ? `(${rows.length})` : undefined}
      actions={view.data && (view.data.links.length ? <Links links={view.data.links} /> : <Box variant="small">{view.data.links_reason}</Box>)}>Use cases</Header>}
      items={rows} trackBy="application_ref" loading={view.isLoading} wrapLines empty={<Empty>No use cases in your scope match these filters.</Empty>} columnDefinitions={[
      { id: "use", header: "Use case", cell: row => row.display_name },
      { id: "lob", header: "Line of business", cell: row => row.lob ?? "unassigned" },
      { id: "health", header: "Health", cell: row => <Status value={row.health} /> },
      { id: "alarms", header: "Alarms", cell: row => row.alarms },
      { id: "cost", header: "Cost", cell: row => <>{observer.costText(row)}<small className="operations-subtext">as of {row.cost_as_of ? recordedTime(row.cost_as_of) : "unknown"}</small></> },
      { id: "quality", header: "Quality", cell: row => observer.errorRateText(row) },
      { id: "reviews", header: "Human review", cell: row => row.pending_reviews ? <Link href="/hitl">{row.pending_reviews} waiting</Link> : "none" },
      { id: "links", header: "Logs and traces", cell: row => <Links links={row.links} /> },
    ]} />
    <Container header={<Header variant="h2" description="Open one trace in X-Ray, or follow one agent session hop by hop.">Traces and sessions</Header>}>
      <SpaceBetween size="l">
        <FormField label="Trace" description="An X-Ray trace ID or a W3C traceparent.">
          <SpaceBetween direction="horizontal" size="xs">
            <Input value={trace} placeholder="X-Ray trace ID or traceparent" onChange={({ detail }) => setTrace(detail.value)} ariaLabel="Trace ID" />
            <Button disabled={!trace.trim()} loading={link.isPending} onClick={() => link.mutate()}>Get X-Ray link</Button>
            {link.data && <Link href={link.data.url} external>{link.data.label}</Link>}
          </SpaceBetween>
        </FormField>
        <ErrorMessage error={link.error} />
        <AgentSessions />
        <PlatformLogs useCase={useCase} />
      </SpaceBetween>
    </Container>
    <FindingsPanel rows={rows} canRaise={canRaise} />
  </SpaceBetween></div>;
}
