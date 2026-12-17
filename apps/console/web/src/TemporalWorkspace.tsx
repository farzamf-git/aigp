// Durable workflows screen: durable-runtime bindings, queue health, worker versions and runs, with Retry and Cancel.
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Alert, Badge, Box, Button, ColumnLayout, Container, ExpandableSection, FormField, Header, Input, KeyValuePairs, Select, SpaceBetween, Table, Tabs } from "@cloudscape-design/components";
import { api } from "./api";
import * as durable from "./durableApi";
import { ErrorMessage, Ref, usePermission, useScope } from "./ui";

type Observation = { availability: string; reason_code?: string | null; source_ref: string; observed_at?: string | null; expires_at?: string | null; verification_ref?: string | null };
type Observed<T> = { value: T | null; observation: Observation };
type Release = { release_ref?: string | null; source_revision?: string | null; sdk_release_ref?: string | null; build_id?: string | null; image_digest?: string | null; configuration_digest?: string | null };
type Namespace = { namespace_binding_ref: string; namespace_name: string; aggregate_scope: string; queue_binding_refs: string[]; observation: Observation };
type Service = { service_binding_ref: string; owner_ref: string; ownership: string; provider_label: string; location_label?: string | null; connection: Observed<string>; observed_versions: Observed<{ server?: string | null; sdk?: string | null; ui?: string | null }>; namespaces: Namespace[] };
type Queue = { queue_binding_ref: string; namespace_binding_ref: string; queue_name: string; task_type: string; backlog_count: Observed<number>; oldest_age_seconds: Observed<number>; arrival_per_second: Observed<number>; dispatch_per_second: Observed<number>; growth_per_second: Observed<number>; coverage: string; pollers: { poller_ref: string; join_state: string; observation: Observation }[] };
type Worker = { worker_version_ref: string; compute_binding_ref: string; intended: Release; observed: Observed<Release>; routing: Observed<string>; task_state: Observed<string>; usable: Observed<boolean> };
type Execution = { execution_binding_ref: string; workflow_id: string; run_id: string; workflow_type: string; native_status: Observed<string>; domain_state: Observed<string>; snapshot_ref: string; snapshot_digest: string; release: Release; verification_refs: string[] };
type Page<T> = { items: T[]; next_cursor: string | null; has_more: boolean; coverage: string };
type History = { event_id: number; event_type: string; event_time: string; safe_outcome_code?: string | null; evidence_refs: string[]; redacted: true };
type LinkView = { kind: string; availability: string; url?: string | null; reason_code?: string | null };

// The /v1/operations/temporal route for one canonical application and environment; anything else throws.
export function temporalUrl(application: string, environment: string, path: string, extra: Record<string, string> = {}) {
  if (!/^application:[A-Za-z0-9_.:-]+$/.test(application) || !/^environment:[A-Za-z0-9_.:-]+$/.test(environment)) throw new Error("Select a canonical application and environment.");
  return `/v1/operations/temporal${path}?${new URLSearchParams({ application_ref: application, environment, ...extra })}`;
}
function Value({ observation, value, missingText }: Observed<string | number | boolean> & { missingText?: string }) {
  const expired = observation.expires_at && (!Number.isFinite(Date.parse(observation.expires_at)) || Date.parse(observation.expires_at) <= Date.now());
  const available = observation.availability === "available" && !expired;
  return <SpaceBetween size="xxs">{available && value !== null ? <strong>{typeof value === "boolean" ? value ? "Yes" : "No" : value}</strong> : <span>{expired ? "Stale" : available && missingText ? missingText : observation.availability.replaceAll("_", " ")}</span>}
    {observation.reason_code && <Box variant="small">{observation.reason_code.replaceAll("_", " ").toLowerCase()}</Box>}
    {observation.observed_at && <Box variant="small">Observed {new Date(observation.observed_at).toLocaleString()}</Box>}
  </SpaceBetween>;
}
function ExecutionDetails({ executionRef, application, environment }: { executionRef: string; application: string; environment: string }) {
  const [tab, setTab] = useState("binding"), [historyCursor, setHistoryCursor] = useState("");
  const canHistory = usePermission("temporal:history:read"), canMetadata = usePermission("temporal:metadata:query"), canEvidence = usePermission("evidence:query");
  const execution = useQuery({ queryKey: ["temporal-run", application, environment, executionRef], queryFn: () => api<Execution>(temporalUrl(application, environment, `/executions/${encodeURIComponent(executionRef)}`)) });
  const history = useQuery({
    queryKey: ["temporal-history", application, environment, executionRef, historyCursor],
    queryFn: () => api<Page<History>>(temporalUrl(application, environment, `/executions/${encodeURIComponent(executionRef)}/history`, historyCursor ? { cursor: historyCursor } : {})),
    enabled: canHistory && tab === "history",
  });
  const metadata = useQuery({
    queryKey: ["temporal-metadata", application, environment, executionRef],
    queryFn: () => api<{ domain_state: Observed<string> }>(temporalUrl(application, environment, `/executions/${encodeURIComponent(executionRef)}/metadata`)),
    enabled: canMetadata && tab === "metadata",
  });
  const links = useQuery({
    queryKey: ["temporal-links", application, environment, executionRef],
    queryFn: () => api<LinkView[]>(temporalUrl(application, environment, `/executions/${encodeURIComponent(executionRef)}/links`)),
    enabled: canEvidence && tab === "links",
  });
  return <Container header={<Header variant="h2" description="Describe and history remain pinned to this exact run. Native workflow state and application business state are separate observations.">Execution details</Header>}>
    <SpaceBetween size="m"><ErrorMessage error={execution.error} retry={() => { void execution.refetch(); }} />
      {execution.data && <><ColumnLayout columns={2}><SpaceBetween size="s"><Box variant="awsui-key-label">Workflow</Box><Ref value={execution.data.workflow_id} /><Box variant="awsui-key-label">Exact run</Box><Ref value={execution.data.run_id} /></SpaceBetween>
        <SpaceBetween size="s"><Box variant="awsui-key-label">Native status</Box><Value {...execution.data.native_status} /><Box variant="awsui-key-label">Application state</Box><Value {...execution.data.domain_state} /></SpaceBetween>
      </ColumnLayout><Tabs i18nStrings={{ scrollLeftAriaLabel: "Scroll run details left", scrollRightAriaLabel: "Scroll run details right" }} activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)} tabs={[
        { id: "binding", label: "Release and lineage", content: <SpaceBetween size="s"><Ref value={execution.data.snapshot_ref} /><Ref value={execution.data.snapshot_digest} />
          {Object.entries(execution.data.release).filter(([, value]) => typeof value === "string").map(([key, value]) => <div key={key}><Box variant="awsui-key-label">{key.replaceAll("_", " ")}</Box><Ref value={value as string} /></div>)}
          {execution.data.verification_refs.map(ref => <Ref key={ref} value={ref} />)}
        </SpaceBetween> },
        ...(canHistory ? [{ id: "history", label: "Redacted history", content: <SpaceBetween size="m"><ErrorMessage error={history.error} retry={() => { void history.refetch(); }} />
          <Table items={history.data?.items ?? []} loading={history.isLoading} loadingText="Reading exact-run history" trackBy="event_id"
            columnDefinitions={[{ id: "id", header: "Event", cell: (item: History) => item.event_id }, { id: "type", header: "Type", cell: (item: History) => item.event_type }, { id: "time", header: "Time", cell: (item: History) => new Date(item.event_time).toLocaleString() }, { id: "outcome", header: "Safe outcome", cell: (item: History) => item.safe_outcome_code ?? "No outcome recorded" }]}
            empty={<Box padding="m">No history events are available on this page.</Box>} />
          {history.data && <Box>Coverage: {history.data.coverage}. Business payloads and credentials are redacted.</Box>}
          <SpaceBetween direction="horizontal" size="s"><Button disabled={!historyCursor} onClick={() => setHistoryCursor("")}>First page</Button>
            <Button disabled={!history.data?.next_cursor} onClick={() => setHistoryCursor(history.data!.next_cursor!)}>Next page</Button></SpaceBetween>
        </SpaceBetween> }] : []),
        ...(canMetadata ? [{ id: "metadata", label: "Safe application metadata", content: <SpaceBetween size="m"><ErrorMessage error={metadata.error} retry={() => { void metadata.refetch(); }} />{metadata.data && <Value {...metadata.data.domain_state} />}</SpaceBetween> }] : []),
        ...(canEvidence ? [{ id: "links", label: "Observability", content: <SpaceBetween size="m"><ErrorMessage error={links.error} retry={() => { void links.refetch(); }} />
          {links.data?.map(item => <div key={item.kind}><Box variant="awsui-key-label">{item.kind.replaceAll("_", " ")}</Box>
            {item.availability === "available" && item.url ? <Button href={item.url} external={item.url.startsWith("https://")}>Open workspace</Button> : <Box>{item.availability.replaceAll("_", " ")}{item.reason_code ? ` · ${item.reason_code}` : ""}</Box>}</div>)}
        </SpaceBetween> }] : []),
      ]} /></>}
    </SpaceBetween>
  </Container>;
}

function DurableRuns({ application }: { application: string }) {
  const client = useQueryClient();
  const canAct = usePermission("execute:resilience");
  const runs = useQuery({ queryKey: ["durable-runs", application], queryFn: () => durable.durableRuns(application) });
  const [cancelling, setCancelling] = useState<string | null>(null), [reason, setReason] = useState("");
  const settled = () => { setCancelling(null); setReason(""); void client.invalidateQueries({ queryKey: ["durable-runs", application] }); };
  const retry = useMutation({ mutationFn: durable.retryRun, onSettled: settled });
  const cancel = useMutation({ mutationFn: (ref: string) => durable.cancelRun(ref, reason.trim()), onSettled: settled });
  const receipt = retry.data ?? cancel.data, busy = retry.isPending || cancel.isPending;
  const useCases = [...new Set((runs.data ?? []).map(item => durable.useCaseOf(item.hookup_ref)))];
  const [drainUseCase, setDrainUseCase] = useState("");
  const drainTarget = drainUseCase || useCases[0] || "";
  // One hour; the override expires on its own and new starts resume.
  const drain = useMutation({ mutationFn: () => durable.drainFlows(application, drainTarget, new Date(Date.now() + 3_600_000).toISOString()) });
  const stepFunctions = (runs.data ?? []).some(item => item.execution_arn.includes(":states:"));
  return <Container header={<Header variant="h2" description="Long-running use-case runs on the durable workflow engine. Retry and Cancel act on one exact run.">Durable runs</Header>}>
    <SpaceBetween size="m">
      <KeyValuePairs columns={2} items={[
        { label: "Engine", value: stepFunctions ? "AWS Step Functions (durable port)" : "Not reported until a run is listed" },
        { label: "Drain scope", value: <Ref value={application} /> },
      ]} />
      <ErrorMessage error={runs.error} retry={() => { void runs.refetch(); }} />
      <ErrorMessage error={retry.error ?? cancel.error} />
      {receipt && <Alert type="success">{receipt.action} {receipt.hookup_ref}: the run is now {receipt.state_after}.{receipt.cancelled_review_refs.length ? ` Cancelled reviews: ${receipt.cancelled_review_refs.join(", ")}.` : ""}</Alert>}
      {!canAct && <Alert type="info">Retry and Cancel need the execute:resilience grant for this use case.</Alert>}
      <Table items={runs.data ?? []} trackBy="hookup_ref" loading={runs.isLoading} loadingText="Loading durable runs" wrapLines ariaLabels={{ tableLabel: "Durable runs" }}
        empty={<Box padding="m">No durable runs are registered for this use case.</Box>} columnDefinitions={[
          { id: "run", header: "Run", cell: item => <Ref value={item.hookup_ref} /> },
          { id: "use", header: "Use case", cell: item => durable.useCaseOf(item.hookup_ref) },
          { id: "state", header: "State", cell: item => item.state },
          { id: "arn", header: "Execution", cell: item => <Ref value={item.execution_arn} /> },
          { id: "actions", header: "Actions", cell: item => <SpaceBetween direction="horizontal" size="xs">
            <Button disabled={!canAct || busy} loading={retry.isPending && retry.variables === item.hookup_ref} onClick={() => retry.mutate(item.hookup_ref)} ariaLabel={`Retry ${item.hookup_ref}`}>Retry</Button>
            <Button disabled={!canAct || busy} onClick={() => setCancelling(item.hookup_ref)} ariaLabel={`Cancel ${item.hookup_ref}`}>Cancel</Button>
          </SpaceBetween> },
        ]} />
      {cancelling && <FormField label={`Reason to cancel ${cancelling}`} description="Recorded with the cancel receipt.">
        <SpaceBetween direction="horizontal" size="xs">
          <Input ariaLabel="Cancel reason" value={reason} onChange={({ detail }) => setReason(detail.value)} />
          <Button variant="primary" disabled={!reason.trim()} loading={cancel.isPending} onClick={() => cancel.mutate(cancelling)}>Cancel run</Button>
          <Button variant="link" onClick={() => setCancelling(null)}>Keep running</Button>
        </SpaceBetween>
      </FormField>}
      <SpaceBetween direction="horizontal" size="xs" alignItems="center">
        {useCases.length > 1 && <Select ariaLabel="Use case to drain" selectedOption={{ value: drainTarget, label: drainTarget }}
          options={useCases.map(value => ({ value, label: value }))} onChange={({ detail }) => setDrainUseCase(detail.selectedOption.value ?? "")} />}
        <Button disabled={!canAct || !drainTarget || drain.isPending} loading={drain.isPending} onClick={() => drain.mutate()} ariaLabel="Drain">Drain</Button>
        <Box variant="small">Drain lets running AIGP hook-up runs of the use case finish and starts no new ones for one hour.</Box>
      </SpaceBetween>
      <ErrorMessage error={drain.error} />
      {drain.data && <Alert type="success">Draining {drain.data.target_ref} until {new Date(drain.data.expires_at).toLocaleString()} ({drain.data.override_ref}).</Alert>}
    </SpaceBetween>
  </Container>;
}

// The durable workflows page.
export function TemporalWorkspace() {
  const scope = useScope(), application = scope.applicationRef, environment = scope.environmentRef;
  const ready = Boolean(application && environment);
  const [, refreshFreshness] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => refreshFreshness(value => value + 1), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  const [serviceRef, setServiceRef] = useState(""), [namespaceRef, setNamespaceRef] = useState(""), [executionRef, setExecutionRef] = useState("");
  const [tab, setTab] = useState("queues"), [cursor, setCursor] = useState("");
  const canRuns = usePermission("temporal:execution:read");
  const canOnboard = usePermission("onboarding:read");
  const services = useQuery({ queryKey: ["temporal-services", application, environment], queryFn: () => api<Service[]>(temporalUrl(application, environment, "/services")), enabled: ready });
  const service = services.data?.find(item => item.service_binding_ref === serviceRef);
  const namespace = service?.namespaces.find(item => item.namespace_binding_ref === namespaceRef);
  const queues = useQuery({ queryKey: ["temporal-queues", application, environment, namespaceRef], queryFn: () => api<Queue[]>(temporalUrl(application, environment, `/namespaces/${encodeURIComponent(namespaceRef)}/queues`)), enabled: ready && Boolean(namespace) && tab === "queues" });
  const workers = useQuery({ queryKey: ["temporal-workers", application, environment, namespaceRef], queryFn: () => api<Worker[]>(temporalUrl(application, environment, "/workers", { namespace_binding_ref: namespaceRef })), enabled: ready && Boolean(namespace) && tab === "workers" });
  const runs = useQuery({ queryKey: ["temporal-runs", application, environment, namespaceRef, cursor], queryFn: () => api<Page<Execution>>(temporalUrl(application, environment, "/executions", { namespace_binding_ref: namespaceRef, ...(cursor ? { cursor } : {}) })), enabled: ready && Boolean(namespace) && tab === "runs" && canRuns });
  if (!ready) return <Alert type="info">Select an application and environment to inspect its authorized Temporal bindings.</Alert>;
  return <SpaceBetween size="l"><Header variant="h1" description="Inspect approved durable-runtime bindings, then queue health, worker versions and exact runs. Provider health and application success remain separate observations.">Durable workflows</Header>
    <div className="enterprise-evidence-strip"><Badge color="blue">Temporal</Badge><Ref value={application} /><Ref value={environment} /><span>Approved provider bindings only</span></div>
    <DurableRuns application={application} />
    <ErrorMessage error={services.error} retry={() => { void services.refetch(); }} />
    <ExpandableSection headerText="Configure an approved durable runtime"><SpaceBetween size="m">
      <Box>The platform owner registers the provider connection and its credentials outside the browser. Application allocation selects only approved service, namespace and queue bindings.</Box>
      <ol className="guide-steps"><li>Register the service connection, location and authority-scoped credential reference.</li>
        <li>Allocate the exact namespace and queues to this application and environment. Shared queue names do not grant access.</li>
        <li>Bind worker versions, compute, image and configuration digests; connect independent health and version observations.</li>
        <li>Register exact workflow/run references and retained history codecs. History and business payload access require separate grants.</li>
        <li>Review any supported routing change through an exact guarded plan. Signal, cancellation and reset remain unavailable until an approved action adapter exists.</li></ol>
      {canOnboard && <Link to="/onboarding">Review application allocation and approved shared services</Link>}
    </SpaceBetween></ExpandableSection>
    <Container header={<Header variant="h2">Allocated Temporal services</Header>}><Table items={services.data ?? []} loading={services.isLoading} loadingText="Loading authorized services" trackBy="service_binding_ref"
      columnDefinitions={[
        { id: "service", header: "Service", cell: item => <Button variant="inline-link" onClick={() => { setServiceRef(item.service_binding_ref); setNamespaceRef(""); setExecutionRef(""); setCursor(""); }}>{item.provider_label}</Button> },
        { id: "ownership", header: "Ownership", cell: item => <Badge color={item.ownership === "shared" ? "blue" : "grey"}>{item.ownership}</Badge> },
        { id: "owner", header: "Owner", cell: item => item.owner_ref }, { id: "location", header: "Location", cell: item => item.location_label ?? "Not recorded" },
        { id: "connection", header: "Connection", cell: item => <Value {...item.connection} /> },
      ]} empty={<Box padding="m">No Temporal service is allocated to this workspace. Onboard a service through an approved platform binding.</Box>} /></Container>
    {service && <Container header={<Header variant="h2" description="Namespaces are authoritative allocations. Search attributes and display labels do not grant access.">{service.provider_label}</Header>}>
      <SpaceBetween size="m"><Ref value={service.service_binding_ref} />
        <FormFieldNamespace namespaces={service.namespaces} value={namespaceRef} onSelect={value => { setNamespaceRef(value); setExecutionRef(""); setCursor(""); }} />
        <ExpandableSection headerText="Observed versions and provenance"><SpaceBetween size="s">
          {service.observed_versions.value
            ? Object.entries(service.observed_versions.value).map(([label, value]) => <div key={label}><Box variant="awsui-key-label">{label}</Box>
              <Value value={value} observation={service.observed_versions.observation} missingText="No version recorded" /></div>)
            : <Value value={null} observation={service.observed_versions.observation} />}
          <Ref value={service.observed_versions.observation.source_ref} />
        </SpaceBetween></ExpandableSection>
      </SpaceBetween>
    </Container>}
    {namespace && <Container header={<Header variant="h2" description={`Aggregate scope: ${namespace.aggregate_scope.replaceAll("_", " ")}. Application-local registered records may provide partial coverage.`}>{namespace.namespace_name}</Header>}>
      <Tabs i18nStrings={{ scrollLeftAriaLabel: "Scroll durable operations left", scrollRightAriaLabel: "Scroll durable operations right" }} activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)} tabs={[
        { id: "queues", label: "Queues", content: <SpaceBetween size="m"><ErrorMessage error={queues.error} retry={() => { void queues.refetch(); }} /><Table items={queues.data ?? []} loading={queues.isLoading} loadingText="Loading queue observations" trackBy={item => `${item.queue_binding_ref}:${item.task_type}`} columnDefinitions={[
          { id: "queue", header: "Queue", cell: item => item.queue_name }, { id: "type", header: "Tasks", cell: item => item.task_type },
          { id: "backlog", header: "Backlog", cell: item => <Value {...item.backlog_count} /> }, { id: "age", header: "Oldest age · seconds", cell: item => <Value {...item.oldest_age_seconds} /> },
          { id: "growth", header: "Growth / second", cell: item => <Value {...item.growth_per_second} /> }, { id: "coverage", header: "Coverage", cell: item => item.coverage },
          { id: "pollers", header: "Pollers and source", cell: item => <ExpandableSection headerText={`Inspect ${item.queue_name} pollers`}>
            <SpaceBetween size="s"><Ref value={item.queue_binding_ref} /><Ref value={item.backlog_count.observation.source_ref} />
              {item.pollers.length ? item.pollers.map(poller => <div key={poller.poller_ref}><Ref value={poller.poller_ref} />
                <Value value={poller.join_state} observation={poller.observation} /></div>) : <Box>No poller observation was returned. This is not a verified zero.</Box>}
              <Box>Arrival / second</Box><Value {...item.arrival_per_second} /><Box>Dispatch / second</Box><Value {...item.dispatch_per_second} />
            </SpaceBetween>
          </ExpandableSection> },
        ]} empty={<Box padding="m">No queue observations are available.</Box>} /></SpaceBetween> },
        { id: "workers", label: "Workers and versions", content: <SpaceBetween size="m"><ErrorMessage error={workers.error} retry={() => { void workers.refetch(); }} /><Table items={workers.data ?? []} loading={workers.isLoading} loadingText="Loading worker observations" trackBy="worker_version_ref" columnDefinitions={[
          { id: "worker", header: "Worker version", cell: item => <Ref value={item.worker_version_ref} /> }, { id: "compute", header: "Compute", cell: item => <Ref value={item.compute_binding_ref} /> },
          { id: "build", header: "Observed build", cell: item => <Value value={item.observed.value?.build_id ?? null} observation={item.observed.observation} /> },
          { id: "routing", header: "Routing", cell: item => <Value {...item.routing} /> }, { id: "state", header: "Compute state", cell: item => <Value {...item.task_state} /> },
          { id: "usable", header: "Usable", cell: item => <Value {...item.usable} /> },
          { id: "versions", header: "Version lineage", cell: item => <ExpandableSection headerText={`Inspect ${item.worker_version_ref} versions`}><SpaceBetween size="s">
            <Box variant="awsui-key-label">Intended release</Box><pre>{JSON.stringify(item.intended, null, 2)}</pre>
            <Box variant="awsui-key-label">Observed release</Box>{item.observed.value ? <pre>{JSON.stringify(item.observed.value, null, 2)}</pre> : <Value value={null} observation={item.observed.observation} />}
            <Ref value={item.observed.observation.source_ref} /><Box>Running compute and poller presence do not establish worker usability or replay compatibility.</Box>
          </SpaceBetween></ExpandableSection> },
        ]} empty={<Box padding="m">No worker versions are registered. A running compute task alone does not prove a usable worker.</Box>} /></SpaceBetween> },
        ...(canRuns ? [{ id: "runs", label: "Exact workflow runs", content: <SpaceBetween size="m"><ErrorMessage error={runs.error} retry={() => { void runs.refetch(); }} />
          <Table items={runs.data?.items ?? []} loading={runs.isLoading} loadingText="Loading authorized workflow runs" trackBy="execution_binding_ref" columnDefinitions={[
            { id: "workflow", header: "Workflow", cell: (item: Execution) => <Button variant="inline-link" onClick={() => setExecutionRef(item.execution_binding_ref)}>{item.workflow_id}</Button> },
            { id: "run", header: "Exact run", cell: (item: Execution) => <Ref value={item.run_id} /> }, { id: "type", header: "Type", cell: (item: Execution) => item.workflow_type },
            { id: "native", header: "Native status", cell: (item: Execution) => <Value {...item.native_status} /> }, { id: "business", header: "Application state", cell: (item: Execution) => <Value {...item.domain_state} /> },
          ]} empty={<Box padding="m">No registered workflow runs appear on this page.</Box>} />
          {runs.data && <Box>Coverage: {runs.data.coverage}. This is not an enterprise-wide total.</Box>}
          <SpaceBetween direction="horizontal" size="s"><Button disabled={!cursor} onClick={() => setCursor("")}>First page</Button>
            <Button disabled={!runs.data?.next_cursor} onClick={() => setCursor(runs.data!.next_cursor!)}>Next page</Button></SpaceBetween>
          {Boolean(executionRef) && <ExecutionDetails key={`${application}:${environment}:${executionRef}`} executionRef={executionRef} application={application} environment={environment} />}
        </SpaceBetween> }] : []),
      ]} />
    </Container>}
  </SpaceBetween>;
}
function FormFieldNamespace({ namespaces, value, onSelect }: { namespaces: Namespace[]; value: string; onSelect: (value: string) => void }) {
  return <Select ariaLabel="Allocated Temporal namespace" selectedOption={value ? { value, label: namespaces.find(item => item.namespace_binding_ref === value)?.namespace_name ?? value } : null}
    options={namespaces.map(item => ({ value: item.namespace_binding_ref, label: item.namespace_name, description: item.aggregate_scope.replaceAll("_", " ") }))}
    placeholder="Select a namespace" onChange={({ detail }) => onSelect(detail.selectedOption.value!)} />;
}
