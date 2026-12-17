// Executor tabs: overview, Execute universal and spoke, Deploy lifecycle and Durable workflows, with the pause and restore panel.
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link as RouterLink, useLocation, useNavigate } from "react-router-dom";
import { Alert, Badge, Box, Button, Container, FormField, Header, Input, Modal, RadioGroup, Select, SpaceBetween, Table, Tabs } from "@cloudscape-design/components";
import * as api from "./api";
import type * as Wire from "./contracts.generated";
import { Empty, ErrorMessage, Ref, usePermission, useScope } from "./ui";
import { TelemetryViews } from "./TelemetryViews";
import { CLIENT_WIDE, executorView, pauseKindLabels, pauseRequest, sharedServers, targetLabel, versionOf, type PauseKind } from "./executorModel";

function Servers({ label, items }: { label: string; items: Wire.McpServerEntry[] }) {
  return <Table items={items} trackBy="server_id" wrapLines ariaLabels={{ tableLabel: label }} empty={<Empty>No MCP servers are approved here yet.</Empty>} columnDefinitions={[
    { id: "server", header: "Server", cell: item => <strong>{item.server_id}</strong> },
    { id: "address", header: "ARN or endpoint", cell: item => <Ref value={item.server_arn ?? item.endpoint} /> },
    { id: "tools", header: "Allowed tools", cell: item => item.tool_policies.map(policy => policy.tool_name).join(", ") },
    { id: "lifecycle", header: "Registry", cell: item => <Badge>{item.lifecycle}</Badge> },
  ]} />;
}

// Pause or restore traffic for the selected scope; changing it needs execute:resilience.
export function PausePanel() {
  const { ref: routingScope } = useScope();
  const canPause = usePermission("execute:resilience");
  const client = useQueryClient();
  const query = useQuery({ queryKey: ["pause", routingScope], queryFn: () => api.pauseState(routingScope), enabled: Boolean(routingScope) });
  const [open, setOpen] = useState(false), [kind, setKind] = useState<PauseKind>("pause"), [tool, setTool] = useState(""), [hours, setHours] = useState(1);
  const [problem, setProblem] = useState<string | null>(null);
  const done = (state: Wire.PauseState) => { client.setQueryData(["pause", routingScope], state); setOpen(false); setProblem(null); };
  const failed = (error: unknown) => {
    setProblem(error instanceof api.ApiError && error.status === 409 ? "The pause record changed. The current state is shown; try again." : error instanceof Error ? error.message : "The request failed.");
    void query.refetch();
  };
  const pause = useMutation({ mutationFn: () => api.pauseTraffic(pauseRequest(routingScope, kind, tool, hours, query.data)), onSuccess: done, onError: failed });
  const restore = useMutation({ mutationFn: (target: string) => api.restoreTraffic({ routing_scope: routingScope, target_ref: target, expected_version: versionOf(query.data, target) }),
    onSuccess: done, onError: failed });
  const blocking = query.data?.blocking_target_refs ?? [];
  const busy = pause.isPending || restore.isPending;
  return <Container header={<Header variant="h2" description="Pause stops every call of this use case at the shared Gateway (TARGET_DISABLED). Disable route stops one tool; Revoke credential stops the client."
    actions={<Button disabled={!canPause || busy || !routingScope} onClick={() => setOpen(true)}>Pause traffic</Button>}>Pause</Header>}>
    <SpaceBetween size="m">
      <ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />
      {problem && <Alert type="error">{problem}</Alert>}
      {!canPause && <Alert type="info">Only an Executor of this use case can pause or restore its traffic.</Alert>}
      {query.data && !query.data.gateway_published && <Alert type="warning">Local development: the pause is recorded here only. No Gateway override document is deployed.</Alert>}
      <div aria-label="Traffic state"><strong>{blocking.includes(CLIENT_WIDE) ? "Paused" : blocking.length ? "Partly paused" : "Serving"}</strong></div>
      <Table items={(query.data?.overrides ?? []).filter(item => blocking.includes(item.target_ref))} trackBy="override_ref" wrapLines loading={query.isLoading}
        ariaLabels={{ tableLabel: "Active pauses" }} empty={<Empty>No pause is active. Traffic is served.</Empty>} columnDefinitions={[
          { id: "target", header: "Target", cell: item => targetLabel(item.target_ref) },
          { id: "reason", header: "Reason", cell: item => item.reason_code },
          { id: "until", header: "Until", cell: item => new Date(item.expires_at).toLocaleString() },
          { id: "restore", header: "Action", cell: item => <Button disabled={!canPause || busy} onClick={() => restore.mutate(item.target_ref)}>Restore traffic</Button> },
        ]} />
    </SpaceBetween>
    <Modal visible={open} onDismiss={() => setOpen(false)} header="Pause traffic" footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs">
      <Button variant="link" onClick={() => setOpen(false)}>Cancel</Button>
      <Button variant="primary" loading={pause.isPending} disabled={kind === "disable_route" && !tool.trim()} onClick={() => pause.mutate()}>{pauseKindLabels[kind]}</Button>
    </SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <Ref value={routingScope} />
        <RadioGroup ariaLabel="What to stop" value={kind} onChange={({ detail }) => setKind(detail.value as PauseKind)} items={(Object.keys(pauseKindLabels) as PauseKind[]).map(value => ({ value, label: pauseKindLabels[value] }))} />
        {kind === "disable_route" && <FormField label="Tool name"><Input ariaLabel="Tool name" value={tool} onChange={({ detail }) => setTool(detail.value)} /></FormField>}
        <FormField label="Lasts"><Select ariaLabel="Pause duration" selectedOption={{ value: String(hours), label: `${hours} h` }}
          options={[1, 8, 24].map(value => ({ value: String(value), label: `${value} h` }))} onChange={({ detail }) => setHours(Number(detail.selectedOption.value))} /></FormField>
      </SpaceBetween>
    </Modal>
  </Container>;
}

const useOverview = () => useQuery({ queryKey: ["executor-overview"], queryFn: api.executorOverview });

function Overview() {
  const overview = useOverview();
  const reviews = useQuery({ queryKey: ["deployment-reviews"], queryFn: api.deploymentReviews });
  const waiting = (reviews.data ?? []).filter(item => item.state === "ready" || item.state === "approved");
  return <SpaceBetween size="l">
      <ErrorMessage error={overview.error ?? reviews.error} retry={() => { void overview.refetch(); void reviews.refetch(); }} />
      <Table header={<Header variant="h2">Pinned bundles</Header>} items={overview.data?.pinned_bundles ?? []} trackBy="scope_ref" loading={overview.isLoading} wrapLines
        empty={<Empty>No signed control bundle is published for your spokes yet.</Empty>} columnDefinitions={[
          { id: "scope", header: "Hub or spoke", cell: item => <Ref value={item.scope_ref} /> },
          { id: "version", header: "Version", cell: item => `v${item.version}` },
          { id: "digest", header: "Digest", cell: item => <Ref value={item.bundle_digest} /> },
          { id: "published", header: "Published", cell: item => new Date(item.published_at).toLocaleString() },
        ]} />
      <Table header={<Header variant="h2" counter={`(${waiting.length})`}>Waiting plans</Header>} items={waiting} trackBy="review_ref" loading={reviews.isLoading} wrapLines
        empty={<Empty>No prepared plan is waiting for approval or execution.</Empty>} columnDefinitions={[
          { id: "review", header: "Plan", cell: item => <RouterLink to={`/execute?view=lifecycle&lifecycle=nominated&review=${encodeURIComponent(item.review_ref)}`}>{item.review_ref}</RouterLink> },
          { id: "state", header: "Waiting for", cell: item => item.state === "ready" ? "Approval" : "Execution" },
          { id: "candidate", header: "Candidate", cell: item => <Ref value={item.candidate_ref} /> },
        ]} />
      <TelemetryViews />
  </SpaceBetween>;
}

function Universal() {
  const overview = useOverview();
  const location = useLocation(), navigate = useNavigate();
  const part = new URLSearchParams(location.search).get("part") === "enforce" ? "enforce" : "shared";
  const bundles = overview.data?.pinned_bundles ?? [];
  return <Tabs activeTabId={part} onChange={({ detail }) => {
    const params = new URLSearchParams(location.search); params.set("part", detail.activeTabId);
    navigate({ pathname: location.pathname, search: params.toString(), hash: location.hash });
  }} ariaLabel="Execute universal views" tabs={[
    { id: "shared", label: "Shared platform and hub policies", content: <SpaceBetween size="l">
      <ErrorMessage error={overview.error} retry={() => { void overview.refetch(); }} />
      <Alert type="info">The shared platform is deployed once, outside the Console. This view shows its status and the signed bundles it enforces; it has no deploy action.</Alert>
      <Container header={<Header variant="h2" description="Hub and spoke policies load from these signed bundles into AgentCore Policy, Bedrock Guardrails and the shared Gateway. They are view only here.">Policies from the signed bundles</Header>}>
        {bundles.length ? <ul className="execution-related" aria-label="Pinned bundles">{bundles.map(item => <li key={item.scope_ref}><Ref value={item.scope_ref} /> v{item.version} <Ref value={item.bundle_digest} /></li>)}</ul>
          : <Empty>{overview.isLoading ? "Loading pinned bundles." : "No signed control bundle is published for your spokes yet."}</Empty>}
      </Container>
      <Container header={<Header variant="h2" description="Shared MCP servers the hub attaches once for every spoke.">Shared MCP servers</Header>}>
        <Servers label="Shared MCP servers" items={sharedServers(overview.data)} /></Container>
    </SpaceBetween> },
    { id: "enforce", label: "Enforcement and interventions", content: <PausePanel /> },
  ]} />;
}

function Spokes() {
  const overview = useOverview();
  const spokes = overview.data?.spokes ?? [];
  return <SpaceBetween size="l">
    <ErrorMessage error={overview.error} retry={() => { void overview.refetch(); }} />
    {!overview.isLoading && !overview.error && !spokes.length && <Empty>You execute for no spoke yet.</Empty>}
    {spokes.map(spoke => <Container key={spoke.spoke_id} header={<Header variant="h2" description={spoke.scope_ref}>{spoke.display_name}</Header>}>
      {spoke.resolved ? <Servers label={`${spoke.display_name} MCP servers`} items={spoke.spoke_servers} /> : <Alert type="warning">{spoke.reason ?? "This spoke's controls do not resolve."}</Alert>}
    </Container>)}
  </SpaceBetween>;
}

// The Executor tabs, selected by ?view=; lifecycle is the Deploy lifecycle tab's content.
export function ExecutorSections({ lifecycle }: { lifecycle: ReactNode }) {
  const location = useLocation(), navigate = useNavigate();
  return <Tabs activeTabId={executorView(location.search)} onChange={({ detail }) => {
    const params = new URLSearchParams(location.search); params.set("view", detail.activeTabId);
    navigate({ pathname: location.pathname, search: params.toString(), hash: location.hash });
  }} i18nStrings={{ scrollLeftAriaLabel: "Show previous Executor sections", scrollRightAriaLabel: "Show next Executor sections" }} tabs={[
    { id: "overview", label: "Overview", content: <Overview /> },
    { id: "universal", label: "Execute universal", content: <Universal /> },
    { id: "spoke", label: "Execute spoke", content: <Spokes /> },
    { id: "lifecycle", label: "Deploy lifecycle", content: lifecycle },
    { id: "durable", label: "Durable workflows", content: <Container header={<Header variant="h2">Durable workflows</Header>}>
      <SpaceBetween size="s"><span>Retry, cancel and inspect durable runs.</span><RouterLink to="/temporal">Open durable workflows</RouterLink></SpaceBetween></Container> },
  ]} />;
}
