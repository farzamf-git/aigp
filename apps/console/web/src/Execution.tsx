// Execute plane screens: the deploy lifecycle tabs, release views, fleet health and deployment lineage, plus the pure
// helpers (step states, tab search params, evidence completeness) their tests cover.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link as RouterLink, useLocation, useNavigate } from "react-router-dom";
import { Alert, Badge, Box, Button, Container, ExpandableSection, FormField, Header, Popover, Select, SpaceBetween, Table, Tabs, Textarea } from "@cloudscape-design/components";
import * as api from "./api";
import type * as Wire from "./contracts.generated";
import { Empty, ErrorMessage, JobDetail, Ref, Status, useNow, usePermission, useScope } from "./ui";
import { HarnessExplorer, HarnessLink } from "./PlatformExplorer";
import { useSession } from "./session";
import { sourceLinkedDeployments } from "./operationsModel";
import { ExecutorSections, PausePanel } from "./ExecutorSections";
import { TelemetryViews } from "./TelemetryViews";
import * as durable from "./durableApi";
import "./ExecutionVisual.css";

type ExecutionStepState = "complete" | "current" | "pending" | "unknown" | "blocked";
// The six deploy steps (Certified to Verified) with a state each; an expired plan before execution shows as blocked.
export function executionStepFacts({ certified, nominated, reviewState, prepared, expired }: {
  certified: boolean; nominated: boolean; reviewState?: string; prepared: boolean; expired: boolean;
}) {
  const approved = ["approved", "executing", "verified"].includes(reviewState ?? "");
  const executed = reviewState === "verified";
  const needsRefresh = expired && ["ready", "approved"].includes(reviewState ?? "");
  const states: ExecutionStepState[] = [
    certified ? "complete" : "unknown",
    nominated ? "complete" : prepared ? "unknown" : certified ? "current" : "pending",
    prepared ? needsRefresh ? "blocked" : "complete" : reviewState === "failed" ? "blocked" : nominated || reviewState === "preparing" ? "current" : "pending",
    approved ? "complete" : prepared && !needsRefresh ? "current" : "pending",
    executed ? "complete" : reviewState === "executing" ? "current" : approved && !needsRefresh ? "current" : "pending",
    reviewState === "verified" ? "complete" : "pending",
  ];
  return ["Certified", "Nominated", "Prepared", "Approved", "Executed", "Verified"].map((label, index) => ({ label, state: states[index] }));
}

// The Releases tab from ?view= (agents, harnesses, else platform), and the search string that selects one.
export function releaseTab(search: string) {
  const view = new URLSearchParams(search).get("view");
  return view === "agents" || view === "harnesses" ? view : "platform";
}
export function releaseTabSearch(search: string, view: string) {
  const params = new URLSearchParams(search);
  params.set("view", view);
  return params.toString();
}

// The five lifecycle tabs of docs/platform-planes.html (Execute > Deploy lifecycle); ids are the ?lifecycle= values.
export const executionTabs = { nominated: "Exact plan and approval", apply: "Hook-up flow", executing: "Running", retiring: "Retiring", observe: "Observability wiring" } as const;
export type ExecutionTab = keyof typeof executionTabs;
const isExecutionTab = (value: string | null): value is ExecutionTab => value !== null && Object.hasOwn(executionTabs, value);
// A review link with no tab opens where its next decision is made: approval of the exact plan.
export function executionTab(search: string): ExecutionTab {
  const lifecycle = new URLSearchParams(search).get("lifecycle");
  return isExecutionTab(lifecycle) ? lifecycle : "nominated";
}
// The search string with ?lifecycle= set; an unknown tab falls back to the plan approval tab.
export function executionTabSearch(search: string, lifecycle: string) {
  const params = new URLSearchParams(search);
  params.set("lifecycle", isExecutionTab(lifecycle) ? lifecycle : "nominated");
  return params.toString();
}


// True only when the review has a plan digest, every readiness report passed in requirement order on the exact target, and every preview has no coverage gaps.
export function reviewEvidenceComplete(review: Pick<api.DeploymentReview, "plan_digest" | "receipt">) {
  const receipt = review.receipt;
  const requirements = receipt?.intent.requirements ?? [];
  const target = receipt?.intent.target;
  return Boolean(review.plan_digest && receipt
    && receipt.readiness.length === requirements.length
    && receipt.readiness.every((report, index) => report.outcome === "passed"
      && report.check_id === requirements[index].check_id && report.target && target
      && ["provider", "scope_ref", "environment", "principal_ref"].every(field =>
        report.target[field as keyof typeof target] === target[field as keyof typeof target])
      && report.target.regions.length === target.regions.length
      && report.target.regions.every((region, position) => region === target.regions[position]))
    && receipt.previews.length > 0 && receipt.previews.every(item => !item.coverage_gaps.length));
}

function VisualMark({ kind }: { kind: "agent" | "target" | "control" | "check" | "route" | "package" | "observation" }) {
  const paths = {
    agent: "M8 4h8v4H8zM5 11h14v9H5zM9 15h.01M15 15h.01M12 8v3M2 14h3M19 14h3",
    target: "M3 4h18v12H3zM8 20h8M12 16v4M7 8h10M7 12h6",
    control: "M12 2 21 6v6c0 5-9 10-9 10S3 17 3 12V6zM8 12l3 3 5-6",
    check: "m5 12 4 4L19 6",
    route: "M3 12h17m-5-5 5 5-5 5",
    package: "m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10M7 4l10 6",
    observation: "M3 12s3-7 9-7 9 7 9 7-3 7-9 7-9-7-9-7M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
  };
  return <svg className="execution-mark" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={paths[kind]} /></svg>;
}

function shortReference(value?: string | null) {
  if (!value) return "Not recorded";
  const name = value.includes(":") ? value.slice(value.lastIndexOf(":") + 1) : value;
  return name.length > 36 ? `${name.slice(0, 20)}…${name.slice(-10)}` : name;
}
function CompactReference({ value }: { value?: string | null }) {
  return <span className="compact-reference" title={value ?? undefined}>{shortReference(value)}</span>;
}

function Facts({ items, label }: { items: { label: string; value: ReactNode }[]; label: string }) {
  return <dl className="execution-facts" aria-label={label}>{items.map(item =>
    <div key={item.label}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}</dl>;
}

function ExecutionRoute({ certified, nominated, reviewState, prepared, expired, context }: Parameters<typeof executionStepFacts>[0] & { context?: ReactNode }) {
  const steps = executionStepFacts({ certified, nominated, reviewState, prepared, expired });
  return <div className="execution-route">
    <div className="execution-route-heading"><h2>Deployment path</h2>{context}</div>
    <ol aria-label="Execution stages">{steps.map((step, index) => <li key={step.label} data-state={step.state}
      aria-current={step.state === "current" && !steps.slice(0, index).some(item => item.state === "current") ? "step" : undefined}>
      <span className="execution-route-node" aria-hidden="true">{step.state === "complete" ? <VisualMark kind="check" /> : index + 1}</span>
      <div><strong>{step.label}</strong><span>{step.state === "unknown" ? "Record unavailable" : step.state === "blocked" ? expired ? "Refresh plan" : "Needs attention" : step.state === "current" ? reviewState === "executing" ? "In progress" : "Next decision" : step.state === "complete" ? "Recorded" : "Awaiting prior step"}</span></div>
    </li>)}</ol>
    <div className="execution-route-help"><HarnessLink harness="ci">Signed certification</HarnessLink><HarnessLink harness="deployment">Guarded deployment</HarnessLink><HarnessLink harness="health">Verification evidence</HarnessLink></div>
  </div>;
}

function CertifiedTopology({ snapshot }: { snapshot: api.AgenticSystem }) {
  return <div className="certified-topology">
    <div className="topology-heading"><VisualMark kind="route" /><div><strong>Certified system topology</strong><span>Configured connections · read only</span></div></div>
    <div className="topology-nodes">
      <section aria-label="Configured entry boundaries"><h4>Entry boundaries</h4>{snapshot.entry_boundaries.length ? snapshot.entry_boundaries.map(ref => <div className="topology-node" key={ref}><VisualMark kind="target" /><Ref value={ref} /></div>) : <span>No entry boundary in the snapshot</span>}</section>
      <section aria-label="Configured agents"><h4>Agents</h4>{snapshot.agents.map(agent => <div className="topology-node" key={agent.agent_ref}><VisualMark kind="agent" /><div><Ref value={agent.agent_ref} /><span>Runtime <CompactReference value={agent.runtime_requirement_ref} /></span></div></div>)}</section>
      <section aria-label="Configured output contracts"><h4>Output contracts</h4>{snapshot.output_contract_refs.length ? snapshot.output_contract_refs.map(ref => <div className="topology-node" key={ref}><VisualMark kind="control" /><Ref value={ref} /></div>) : <span>No system output contract in the snapshot</span>}</section>
    </div>
    <ExpandableSection headerText={`Inspect ${snapshot.edges.length} configured connections`}>
      {snapshot.edges.length ? <ul className="topology-edges">{snapshot.edges.map(edge => <li key={edge.edge_ref}><Ref value={edge.source_ref} /><div><VisualMark kind="route" /><span>{edge.operation}</span></div><Ref value={edge.target_ref} /></li>)}</ul> : <Empty>No connections are recorded in this certified snapshot.</Empty>}
    </ExpandableSection>
  </div>;
}

type FleetWorkspace = { safeRef: string; label: string };
type FleetHealthProps = {
  embedded?: boolean;
  suppliedRows?: api.FleetDeployment[];
  loading?: boolean;
  workspaceForRow?: (row: api.FleetDeployment) => FleetWorkspace | undefined;
  renderWithinWorkspace?: (row: api.FleetDeployment, details: ReactNode) => ReactNode;
};
function fleetRowKey(row: api.FleetDeployment, workspaceForRow?: FleetHealthProps["workspaceForRow"]) {
  return JSON.stringify([workspaceForRow?.(row)?.safeRef ?? row.application_ref, row.environment, row.deployment_ref]);
}
function FleetOverview({ rows, workspaceForRow }: { rows: api.FleetDeployment[]; workspaceForRow?: FleetHealthProps["workspaceForRow"] }) {
  const [selectedRef, setSelectedRef] = useState("");
  const selected = rows.find(item => fleetRowKey(item, workspaceForRow) === selectedRef) ?? rows[0];
  if (!selected) return null;
  return <section className="fleet-visual" aria-label="Fleet deployment overview">
    <div className="fleet-selector"><div className="fleet-selector-heading"><VisualMark kind="target" /><strong>Registered deployments</strong></div>
      {rows.map(item => <button type="button" key={fleetRowKey(item, workspaceForRow)}
        title={item.deployment_ref} data-deployment-ref={item.deployment_ref}
        className={item === selected ? "selected" : ""} aria-pressed={item === selected} onClick={() => setSelectedRef(fleetRowKey(item, workspaceForRow))}>
        {workspaceForRow && <span>{workspaceForRow(item)?.label ?? "Workspace unavailable"}</span>}
        <strong><CompactReference value={item.system_ref} /></strong><span><CompactReference value={item.target_ref} /></span><Status value={item.runtime_status} />
      </button>)}
    </div>
    <div className="fleet-inspection">
      <div className="fleet-inspection-heading"><h2><CompactReference value={selected.system_ref} /></h2><span>{workspaceForRow && <>{workspaceForRow(selected)?.label ?? "Workspace unavailable"} · </>}Verified {new Date(selected.verified_at).toLocaleString()}</span></div>
      <Facts label="Deployment at a glance" items={[
        { label: "Where", value: <><CompactReference value={selected.environment} /><span>{selected.provider} · <CompactReference value={selected.target_ref} /></span></> },
        { label: "Who", value: <><CompactReference value={selected.runtime_owner_ref} /><span>Deployed by <CompactReference value={selected.deployed_by_ref} /></span></> },
        { label: "Version", value: <>{selected.setup_snapshot ? `System ${selected.setup_snapshot.version}` : "No certified system snapshot recorded"}<span>Release <CompactReference value={selected.release_id} /></span></> },
      ]} />
      <div className="fleet-observation">
        <VisualMark kind="observation" /><div><strong>Latest runtime evidence</strong><span>Telemetry: {selected.telemetry_status}</span></div><Status value={selected.runtime_status} />
      </div>
      <Facts label="Observation provenance" items={[
        { label: "Runtime inventory", value: selected.runtime_observation_ref ? <><CompactReference value={selected.runtime_source} /><span>{selected.runtime_observed_at ? new Date(selected.runtime_observed_at).toLocaleString() : "No observation timestamp recorded"}</span></> : "No runtime observation" },
        { label: "Deployment health", value: <><Status value={selected.health_status} /><span>{selected.freshness_seconds != null ? `${selected.freshness_seconds}s since observation` : "No health observation timestamp recorded"}</span></> },
        { label: "Inventory valid until", value: selected.runtime_expires_at ? new Date(selected.runtime_expires_at).toLocaleString() : "No validity window recorded" },
      ]} />
      {selected.setup_snapshot ? <CertifiedTopology snapshot={selected.setup_snapshot} /> : <Empty>Certified topology is unavailable for this historical deployment.</Empty>}
      <div className="execution-related"><HarnessLink harness="agentcore_runtime">Runtime inventory boundary</HarnessLink><HarnessLink harness="observability">Observability contracts</HarnessLink></div>
    </div>
  </section>;
}

// A deployment's lineage refs as an ordered strip.
export function Lineage({ refs }: { refs: { label: string; value?: string | null }[] }) {
  return <ol className="lineage-strip" aria-label="Deployment lineage">{refs.map(item =>
    <li key={item.label}><span>{item.label}</span><Ref value={item.value} /></li>)}</ol>;
}

function FleetDetails({ item, jobEvidenceAllowed = true }: { item: api.FleetDeployment; jobEvidenceAllowed?: boolean }) {
  const [expanded, setExpanded] = useState(false);
  return <ExpandableSection headerText="Inspect setup and lineage" expanded={expanded} onChange={({ detail }) => setExpanded(detail.expanded)}>
    <SpaceBetween size="m">
      <Lineage refs={[{ label: "Source", value: item.source_revision }, { label: "Controls", value: item.control_profile_ref },
        { label: "Candidate", value: item.candidate_ref }, { label: "Review", value: item.review_ref },
        { label: "Verification", value: item.evidence_refs.at(-1) }]} />
      <div className="agent-list" aria-label="Deployed agents">{item.agent_refs.map(ref => <Ref key={ref} value={ref} />)}</div>
      {item.delivery_setup_snapshot ? <ExpandableSection headerText="Certified delivery choices">
        <SpaceBetween size="m"><Facts label="Original workload delivery" items={[
          { label: "Use case", value: item.delivery_setup_snapshot.use_case },
          { label: "Accountable owner", value: <Ref value={item.delivery_setup_snapshot.owner_ref} /> },
          { label: "SDK selection", value: <Ref value={item.delivery_setup_snapshot.sdk_ref} /> },
          { label: "Runtime selection", value: <Ref value={item.delivery_setup_snapshot.runtime_ref} /> },
          { label: "Orchestration", value: <Ref value={item.delivery_setup_snapshot.orchestration_ref} /> },
          { label: "Workload identity", value: <Ref value={item.delivery_setup_snapshot.identity_ref} /> },
        ]} /><p>These choices belong to the certified release. Current runtime activity and provider observations retain their separate evidence.</p>
          <pre>{JSON.stringify(item.delivery_setup_snapshot, null, 2)}</pre></SpaceBetween>
      </ExpandableSection> : <Box color="text-body-secondary">Original delivery choices are unavailable for this historical release.</Box>}
      {item.runtime_observation_ref && <ExpandableSection headerText="Runtime observation">
        <SpaceBetween size="s">
          <Lineage refs={[{ label: "Observation", value: item.runtime_observation_ref }, { label: "Owner", value: item.runtime_owner_ref },
            { label: "Location", value: item.runtime_location_ref }, { label: "Source", value: item.runtime_source }]} />
          <Box>Observed {item.runtime_observed_at ? new Date(item.runtime_observed_at).toLocaleString() : "timestamp not recorded"}; valid until {item.runtime_expires_at ? new Date(item.runtime_expires_at).toLocaleString() : "validity window not recorded"}.</Box>
          <div aria-label="Runtime evidence">{item.runtime_evidence_refs.map(ref => <Ref key={ref} value={ref} />)}</div>
        </SpaceBetween>
      </ExpandableSection>}
      {item.setup_snapshot ? <ExpandableSection headerText="Certified configuration"><pre>{JSON.stringify(item.setup_snapshot, null, 2)}</pre></ExpandableSection> :
        <Box color="text-body-secondary">The original configuration snapshot is unavailable for this historical deployment.</Box>}
      {expanded && item.lineage_refs.find(ref => ref.startsWith("job:")) && (jobEvidenceAllowed
        ? <JobDetail jobRef={item.lineage_refs.find(ref => ref.startsWith("job:"))!} />
        : <Box color="text-body-secondary">An exact use-case workspace is required to inspect execution job evidence.</Box>)}
    </SpaceBetween>
  </ExpandableSection>;
}

// Fleet health table for the selected scope, or for rows the caller supplies.
export function FleetHealth({ embedded = false, suppliedRows, loading = false, workspaceForRow, renderWithinWorkspace }: FleetHealthProps) {
  const { applicationRef, environmentRef } = useScope();
  const supplied = suppliedRows !== undefined;
  const query = useQuery({ queryKey: ["fleet"], queryFn: api.fleet, refetchInterval: supplied ? false : 30_000, enabled: !supplied });
  const rows = suppliedRows ?? query.data?.filter(item => item.application_ref === applicationRef && item.environment === environmentRef) ?? [];
  const pending = supplied ? loading : query.isLoading;
  return <div className="execution-visual-surface"><SpaceBetween size="l">
    <Header variant={embedded ? "h2" : "h1"} description="Inspect registered systems, their configured topology, and the latest observation.">Fleet health</Header>
    {!supplied && <ErrorMessage error={query.error} retry={() => { void query.refetch(); }} />}
    {pending && <Box color="text-body-secondary">Loading registered deployments and observations…</Box>}
    <FleetOverview rows={rows} workspaceForRow={workspaceForRow} />
    <ExpandableSection headerText="How to interpret runtime and health evidence">
      <Alert type="info">A verified deployment records what was installed. Current runtime state and telemetry require fresh adopter observations. Missing or expired evidence is labelled by its source and recovery step. The topology shows certified configuration.</Alert>
    </ExpandableSection>
    <Table trackBy={item => fleetRowKey(item, workspaceForRow)} items={rows} loading={pending} wrapLines
      header={<Header variant="h2" counter={`(${rows.length})`}>Current deployments</Header>}
      empty={<Empty>No verified deployments are registered in this environment. Execute a certified candidate to establish deployment evidence.</Empty>}
      columnDefinitions={[
        ...(workspaceForRow ? [{ id: "workspace", header: "Use case / environment", cell: (item: api.FleetDeployment) => workspaceForRow(item)?.label ?? "Workspace unavailable" }] : []),
        { id: "system", header: "System / agents", cell: item => <><Ref value={item.system_ref} /><div>{item.agent_refs.length ? item.agent_refs.join(", ") : "Agent snapshot unavailable"}</div></> },
        { id: "where", header: "Where", cell: item => <><Ref value={item.environment} /><div>{item.provider}</div><Ref value={item.target_ref} />{item.runtime_location_ref && <Ref value={item.runtime_location_ref} />}</> },
        { id: "version", header: "Version / release / source", cell: item => <>{item.setup_snapshot ? <div>System version {item.setup_snapshot.version}</div> : <div>No certified system snapshot recorded</div>}<Ref value={item.release_id} /><Ref value={item.source_revision} /></> },
        { id: "who", header: "Owner / deployed by", cell: item => <>{item.runtime_owner_ref && <div>Runtime owner <Ref value={item.runtime_owner_ref} /></div>}<div>Deployed by <Ref value={item.deployed_by_ref} /></div></> },
        { id: "runtime", header: "Runtime", cell: item => <><Status value={item.runtime_status} /><div>Telemetry: {item.telemetry_status}</div></> },
        { id: "health", header: "Deployment health evidence", cell: item => <><Status value={item.health_status} /><div>{item.health_observed_at ? new Date(item.health_observed_at).toLocaleString() : "No current observation"}</div>{item.freshness_seconds != null && <div>{item.freshness_seconds}s since observation</div>}</> },
        { id: "lineage", header: "Setup / lineage", cell: item => renderWithinWorkspace
          ? renderWithinWorkspace(item, <FleetDetails item={item} />) : <FleetDetails item={item} jobEvidenceAllowed={!supplied} /> },
      ]} />
  </SpaceBetween></div>;
}

// The question the Deployment Planning agent gets: the review's refs and plan digest against the pinned bundles.
export function planCheckQuestion(review: Pick<api.DeploymentReview, "review_ref" | "candidate_ref" | "target_ref" | "plan_digest">, bundles: Wire.PinnedBundle[]) {
  const pinned = bundles.map(item => `${item.scope_ref} v${item.version} ${item.bundle_digest}`).join("; ") || "none recorded";
  return `Check deployment review ${review.review_ref} (candidate ${review.candidate_ref}, target ${review.target_ref}, plan ${review.plan_digest ?? "not prepared"}) against the pinned control bundles: ${pinned}. List anything the plan adds, changes or omits that the bundles do not allow.`;
}

function PlanCheck({ review, applicationRef }: { review: api.DeploymentReview; applicationRef: string }) {
  const overview = useQuery({ queryKey: ["executor-overview"], queryFn: api.executorOverview });
  const bundles = overview.data?.pinned_bundles ?? [];
  const check = useMutation({ mutationFn: () => api.deploymentPlanCheck({ persona: "execute", scope_ref: applicationRef, question: planCheckQuestion(review, bundles) }) });
  const proposal = check.data;
  return <Container header={<Header variant="h2" description="The Deployment Planning agent reads the plan and the pinned signed bundles and reports differences. It advises only; the deployment gates still decide."
    actions={<Button disabled={!overview.data || !applicationRef} loading={check.isPending} onClick={() => check.mutate()}>Check plan against bundles</Button>}>Plan check</Header>}>
    <SpaceBetween size="m">
      <ErrorMessage error={overview.error ?? check.error} retry={overview.error ? () => { void overview.refetch(); } : undefined} />
      <Facts label="Pinned bundles" items={bundles.length ? bundles.map(item => ({ label: item.scope_ref, value: <>v{item.version} <CompactReference value={item.bundle_digest} /></> }))
        : [{ label: "Pinned bundles", value: overview.isLoading ? "Loading" : "No signed bundle is pinned for your spokes" }]} />
      {proposal && (proposal.status === "unavailable"
        ? <Alert type="warning" header="Plan check unavailable">{proposal.summary}</Alert>
        : <Alert type="info" header="Agent finding (advisory)"><SpaceBetween size="xs">
          <span>{proposal.summary}</span>
          {proposal.answer && <span>{proposal.answer}</span>}
          {proposal.recommendations.length > 0 && <ul aria-label="Plan check findings">{proposal.recommendations.map(item => <li key={item}>{item}</li>)}</ul>}
          {Object.keys(proposal.proposed_configuration).length > 0 && <ExpandableSection headerText="Proposed plan"><pre>{JSON.stringify(proposal.proposed_configuration, null, 2)}</pre></ExpandableSection>}
          <Box variant="small">{proposal.agent_id}{proposal.prompt_version ? ` · ${proposal.prompt_version}` : ""}{proposal.model_ref ? ` · ${proposal.model_ref}` : ""}</Box>
        </SpaceBetween></Alert>)}
    </SpaceBetween>
  </Container>;
}

function HookupRollback() {
  const { applicationRef } = useScope();
  const canRollback = usePermission("execute:approve");
  const client = useQueryClient();
  const runs = useQuery({ queryKey: ["durable-runs", applicationRef], queryFn: () => durable.durableRuns(applicationRef), enabled: Boolean(applicationRef) });
  const rollback = useMutation({ mutationFn: (ref: string) => durable.rollbackHookup(ref),
    onSettled: () => client.invalidateQueries({ queryKey: ["durable-runs", applicationRef] }) });
  return <Container header={<Header variant="h2" description="Restores the stage's earlier approved kit digest as a new hook-up attempt. The server refuses it while the use case is paused or draining, or when no earlier digest was approved.">Rollback</Header>}>
    <SpaceBetween size="m">
      <ErrorMessage error={runs.error ?? rollback.error} retry={runs.error ? () => { void runs.refetch(); } : undefined} />
      {rollback.data && <Alert type="success">Rollback started as {rollback.data.hookup_ref}{rollback.data.rollback_of ? `, restoring the kit before ${rollback.data.rollback_of}` : ""}.</Alert>}
      {!canRollback && <Alert type="info">Rollback needs the Executor approve grant.</Alert>}
      <Table items={runs.data ?? []} trackBy="hookup_ref" loading={runs.isLoading} wrapLines ariaLabels={{ tableLabel: "Hook-up runs" }}
        empty={<Empty>No hook-up run is recorded for this use case.</Empty>} columnDefinitions={[
          { id: "run", header: "Hook-up run", cell: item => <CompactReference value={item.hookup_ref} /> },
          { id: "state", header: "State", cell: item => <Status value={item.state} /> },
          { id: "action", header: "Action", cell: item => <Button disabled={!canRollback || rollback.isPending} onClick={() => rollback.mutate(item.hookup_ref)}>Roll back this stage</Button> },
        ]} />
    </SpaceBetween>
  </Container>;
}

function DeploymentWorkspace() {
  const { applicationRef, environmentRef } = useScope();
  const session = useSession();
  const mounted = useRef(false);
  const mutationOrigin = useRef<{ href: string; historyKey: unknown; isCurrentSession: () => boolean } | undefined>(undefined);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const navigate = useNavigate(), location = useLocation(), queryClient = useQueryClient(), now = useNow();
  const candidateQuery = useQuery({ queryKey: ["execution-candidates", applicationRef], queryFn: () => api.executionCandidates(applicationRef), refetchInterval: 3000 });
  const targetsQuery = useQuery({ queryKey: ["targets"], queryFn: api.deploymentTargets });
  const reviewsQuery = useQuery({ queryKey: ["deployment-reviews"], queryFn: api.deploymentReviews, refetchInterval: 3000 });
  const nominationQuery = useQuery({ queryKey: ["execute-nominations"], queryFn: api.executionNominations, refetchInterval: 3000 });
  const [candidateRef, setCandidateRef] = useState(""), [targetRef, setTargetRef] = useState(""), [choosing, setChoosing] = useState(false);
  const candidates = candidateQuery.data ?? [];
  const targets = targetsQuery.data?.filter(item => item.application_ref === applicationRef && item.environment === environmentRef) ?? [];
  const scopedNominations = nominationQuery.data?.filter(item => item.application_ref === applicationRef && item.environment === environmentRef) ?? [];
  const nominations = scopedNominations.filter(item => item.state === "nominated");
  const retiredNominations = scopedNominations.filter(item => item.state === "retired");
  const reviews = reviewsQuery.data?.filter(item => item.application_ref === applicationRef && item.environment === environmentRef) ?? [];
  const selectedReview = new URLSearchParams(location.search).get("review") ?? "";
  const selectedNominationRef = new URLSearchParams(location.search).get("nomination") ?? "";
  const routeNomination = nominations.find(item => item.nomination_ref === selectedNominationRef);
  const review = selectedReview ? reviews.find(item => item.review_ref === selectedReview) : choosing ? undefined :
    undefined;
  const candidate = candidates.find(item => item.candidate_ref === (routeNomination?.candidate_ref ?? candidateRef));
  const target = targets.find(item => item.target_ref === (routeNomination?.target_ref ?? targetRef));
  const reviewedCandidate = candidates.find(item => item.candidate_ref === review?.candidate_ref);
  const receipt = review?.receipt;
  const expired = !Number.isFinite(Date.parse(review?.expires_at ?? "")) || Date.parse(review?.expires_at ?? "") <= now;
  const complete = review ? reviewEvidenceComplete(review) : false;
  const canPrepare = usePermission("execute:prepare"), canApprove = usePermission("execute:approve"), canExecute = usePermission("execute:promote"), canRetire = usePermission("execute:retire");
  const [requiresFreshPlan, setRequiresFreshPlan] = useState(false);
  const [retirementReason, setRetirementReason] = useState(""), [retirementText, setRetirementText] = useState(""), [retirementEditing, setRetirementEditing] = useState(false), [retirementNeedsRefresh, setRetirementNeedsRefresh] = useState(false);
  function selectReview(ref: string, tab: ExecutionTab = executionTab(window.location.search)) {
    // BrowserRouter writes history before its React transition commits. Use
    // the current browser URL so a stale render cannot push the same review
    // twice, discard newer query parameters, or undo navigation away.
    const current = new URL(window.location.href);
    if (current.pathname.replace(/\/+$/, "") !== "/execute") return;
    const search = new URLSearchParams(current.search);
    if (ref && search.get("review") === ref && executionTab(current.search) === tab) return;
    search.delete("nomination");
    if (ref) { search.set("review", ref); search.set("lifecycle", tab); }
    else { search.delete("review"); search.set("lifecycle", "nominated"); }
    const nextSearch = search.toString();
    if (new URLSearchParams(current.search).toString() === nextSearch) return;
    navigate({ pathname: "/execute", search: nextSearch, hash: current.hash });
  }
  function startOperation(operation: string) {
    mutationOrigin.current = { href: window.location.href, historyKey: window.history.state?.key, isCurrentSession: session.isCurrentSession };
    action.mutate(operation);
  }
  const action = useMutation({ mutationFn: async (operation: string) => {
    if (!mutationOrigin.current?.isCurrentSession()) throw new Error("Your session changed. Review a fresh deployment plan.");
    if (operation === "prepare") {
      if (!candidate || !target) throw new Error("Choose a certified candidate and target.");
      if (!nominations.some(item => item.candidate_ref === candidate.candidate_ref && item.target_ref === target.target_ref)) {
        throw new Error("This candidate has not been nominated for this target. Ask a Builder to nominate it from Build.");
      }
      return api.prepareDeployment(candidate.candidate_ref, target.target_ref);
    }
    if (!review) throw new Error("Prepare a deployment review first.");
    return operation === "approve" ? api.approveDeployment(review) : api.executeDeployment(review);
  }, onSuccess: async result => {
    // Browser Back remains available during a request. Update the records,
    // but only follow the result while the user is still at its origin entry.
    if (mounted.current && mutationOrigin.current?.isCurrentSession() && mutationOrigin.current?.href === window.location.href
      && mutationOrigin.current.historyKey === window.history.state?.key) {
      setChoosing(false); selectReview(result.review_ref); setRequiresFreshPlan(false);
    }
    await queryClient.invalidateQueries({ queryKey: ["deployment-reviews"] });
    await queryClient.invalidateQueries({ queryKey: ["fleet"] });
    await queryClient.invalidateQueries({ queryKey: ["agent-releases"] });
  }, onError: error => { if (error instanceof api.ApiError && error.status === 409) setRequiresFreshPlan(true); } });
  const reviewState = review && expired && ["ready", "approved"].includes(review.state) ? "expired" : review?.state;
  const selectedNomination = nominations.find(item => item.candidate_ref === (review?.candidate_ref ?? candidate?.candidate_ref) &&
    item.target_ref === (review?.target_ref ?? target?.target_ref));
  // An explicit handoff remains bound to its own record, including after it
  // disappears or retires. Another handoff for the same pair is not a substitute.
  const preparationNomination = selectedNominationRef ? routeNomination : nominations.find(item =>
    item.candidate_ref === candidate?.candidate_ref && item.target_ref === target?.target_ref);
  const retirementPayload = preparationNomination ? {
    expected_nominated_at: preparationNomination.nominated_at,
    expected_governance_digest: preparationNomination.governance_digest,
    reason: retirementReason,
  } : null;
  const retirementJSON = retirementEditing ? retirementText : JSON.stringify(retirementPayload, null, 2);
  let retirementBody: NonNullable<typeof retirementPayload> | undefined;
  let retirementError = "";
  try {
    const value = JSON.parse(retirementJSON);
    if (!preparationNomination || !value || typeof value !== "object" || Array.isArray(value)
      || Object.keys(value).some(key => !["expected_nominated_at", "expected_governance_digest", "reason"].includes(key))
      || value.expected_nominated_at !== preparationNomination.nominated_at
      || value.expected_governance_digest !== preparationNomination.governance_digest
      || typeof value.reason !== "string" || !value.reason.trim() || value.reason.length > 1000) retirementError = "Keep the current nomination timestamp and governance digest, and enter a reason of 1–1000 characters.";
    else retirementBody = value;
  } catch { retirementError = "Enter a valid JSON retirement payload."; }
  const retirement = useMutation({ mutationFn: (origin: { nominationRef: string; body: NonNullable<typeof retirementPayload>; isCurrentSession: () => boolean }) => {
    if (!origin.isCurrentSession()) throw new Error("Your session changed. Review this nomination again.");
    return api.retireNomination(origin.nominationRef, origin.body);
  }, onSuccess: async (_, origin) => {
    await queryClient.invalidateQueries({ queryKey: ["execute-nominations"] });
    if (mounted.current && origin.isCurrentSession()) { setRetirementReason(""); setRetirementText(""); setRetirementEditing(false); }
  }, onError: error => { if (error instanceof api.ApiError && error.status === 409) setRetirementNeedsRefresh(true); } });
  const busy = action.isPending || retirement.isPending;
  const effects = receipt?.previews.flatMap(item => item.effects) ?? [];
  const lifecycle = executionTab(location.search);
  const selectNomination = (item: api.CandidateNomination, view: "nominated" | "retiring") => {
    const current = new URL(window.location.href);
    if (busy || current.pathname.replace(/\/+$/, "") !== "/execute") return;
    setCandidateRef(item.candidate_ref); setTargetRef(item.target_ref); setChoosing(true);
    const search = new URLSearchParams(current.search);
    search.delete("review"); search.set("lifecycle", view); search.set("nomination", item.nomination_ref);
    const nextSearch = search.toString();
    if (new URLSearchParams(current.search).toString() === nextSearch) return;
    navigate({ pathname: "/execute", search: nextSearch, hash: current.hash });
  };
  const retirementForm = preparationNomination && <ExpandableSection headerText="Retire this nomination">
        <SpaceBetween size="m"><Box>Retirement withdraws this candidate from the execution queue. Existing deployment records and running resources remain under their lifecycle owner.</Box>
          <FormField label="Retirement reason"><Textarea value={retirementReason} rows={2} disabled={retirement.isPending || retirementEditing} onChange={({ detail }) => setRetirementReason(detail.value)} /></FormField>
          <FormField label="Nomination retirement JSON" errorText={retirementError}><Textarea value={retirementJSON} rows={6} disabled={retirement.isPending} onChange={({ detail }) => { setRetirementEditing(true); setRetirementText(detail.value); }} /></FormField>
          {retirementEditing && <Button disabled={retirement.isPending} onClick={() => { setRetirementEditing(false); setRetirementText(""); }}>Return to visual retirement</Button>}
          {retirementNeedsRefresh && <Alert type="warning">This nomination changed. Refresh the nominations before preparing retirement again.</Alert>}
          <ErrorMessage error={retirement.error} />
          <Button variant="primary" loading={retirement.isPending} disabled={!retirementBody || !canRetire || retirement.isPending || action.isPending || retirementNeedsRefresh}
            onClick={() => { if (retirementBody) retirement.mutate({ nominationRef: preparationNomination.nomination_ref, body: retirementBody, isCurrentSession: session.isCurrentSession }); }}>Apply nomination retirement</Button>
          {retirementNeedsRefresh && <Button onClick={() => { void nominationQuery.refetch().then(result => { if (!result.isError) { setRetirementNeedsRefresh(false); retirement.reset(); } }); }}>Refresh nominations</Button>}
        </SpaceBetween>
      </ExpandableSection>;
  const promotionPanel = <Container header={<Header variant="h2" description="Select a signed candidate and its nominated target."
      actions={<Button variant="primary" disabled={!candidate || !target || !canPrepare || !nominations.some(item => item.candidate_ref === candidate?.candidate_ref && item.target_ref === target?.target_ref) || busy}
        loading={action.isPending && action.variables === "prepare"} onClick={() => startOperation("prepare")}>Prepare deployment</Button>}>Promote candidate</Header>}>
      <div className="execution-setup">
        <div><Box variant="awsui-key-label">Certified candidate</Box><Select ariaLabel="Certified candidate" disabled={busy}
          selectedOption={candidate ? { value: candidate.candidate_ref, label: candidate.candidate_ref } : null}
          options={candidates.map(item => ({ value: item.candidate_ref, label: item.candidate_ref, description: item.source_revision }))}
          onChange={({ detail }) => { setCandidateRef(detail.selectedOption.value!); setTargetRef(target?.target_ref ?? ""); setChoosing(true); selectReview(""); }}
          placeholder="Complete a CI run first" /></div>
        <div><Box variant="awsui-key-label">Deployment target</Box><Select ariaLabel="Deployment target" disabled={busy}
          selectedOption={target ? { value: target.target_ref, label: target.display_name } : null}
          options={targets.map(item => ({ value: item.target_ref, label: item.display_name, description: item.provider }))}
          onChange={({ detail }) => { setTargetRef(detail.selectedOption.value!); setCandidateRef(candidate?.candidate_ref ?? ""); setChoosing(true); selectReview(""); }}
          placeholder="No authorized target" /></div>
      </div>
      <div className="execution-setup-state"><VisualMark kind={preparationNomination ? "check" : "control"} />
        <span>{preparationNomination ? "Builder nomination recorded for this candidate and target." : "A Builder must nominate this candidate for the selected target before preparation."}</span>
        <HarnessLink harness="cd">Deployment gates</HarnessLink>
      </div>
      {candidate && <Lineage refs={[{ label: "Source", value: candidate.source_revision }, { label: "System", value: candidate.system_ref },
        { label: "Controls", value: candidate.control_profile_ref }, { label: "Certified artifact", value: candidate.artifact_digest }]} />}
      {candidate && <ExpandableSection headerText="Inspect candidate certification">
        <SpaceBetween size="m"><Facts label="Candidate certification" items={[
          { label: "Release", value: <Ref value={candidate.release_id} /> }, { label: "Signature", value: <Ref value={candidate.signature_ref} /> },
          { label: "CI profile", value: <Ref value={candidate.ci_profile_ref} /> }, { label: "System digest", value: <Ref value={candidate.system_digest} /> },
          { label: "Control digest", value: <Ref value={candidate.control_profile_digest} /> }, { label: "Artifact", value: <Ref value={candidate.artifact_ref} /> },
        ]} />
        <Table items={candidate.gate_outcomes ?? []} wrapLines empty={<Empty>This historical candidate has no individual gate outcomes recorded. Inspect its signed CI evidence before inferring which checks passed.</Empty>}
          columnDefinitions={[
            { id: "gate", header: "Certified gate", cell: item => <Ref value={item.check_ref} /> },
            { id: "kind", header: "Kind", cell: item => <Badge>{item.kind}</Badge> },
            { id: "state", header: "Outcome", cell: item => <Status value={item.state} /> },
            { id: "evidence", header: "Evidence", cell: item => item.evidence_refs.map(ref => <Ref key={ref} value={ref} />) },
          ]} />
        {candidate.build_setup_snapshot && <ExpandableSection headerText="Original certified delivery choices"><pre>{JSON.stringify(candidate.build_setup_snapshot, null, 2)}</pre></ExpandableSection>}
        </SpaceBetween>
      </ExpandableSection>}
    </Container>;
  const reviewPanel = review ? <SpaceBetween size="l">
      <Container header={<Header variant="h2" description="The exact plan is the fingerprinted list of changes below. Approval covers this list only; any change needs a new plan and a new approval."
        actions={<Button variant="primary" disabled={review.state !== "ready" || expired || !canApprove || !complete || busy || requiresFreshPlan}
          loading={action.isPending && action.variables === "approve"}
          onClick={() => startOperation("approve")}>Approve exact plan</Button>}>Deployment review</Header>}>
        <SpaceBetween size="m"><Status value={reviewState ?? "unknown"} />
          <Lineage refs={[{ label: "Source", value: reviewedCandidate?.source_revision }, { label: "Controls", value: reviewedCandidate?.control_profile_ref },
            { label: "Candidate", value: review.candidate_ref }, { label: "Target", value: review.target_ref }, { label: "Exact plan", value: review.plan_digest }]} />
          {review.failure && <Alert type="error">{review.failure}</Alert>}
          {receipt ? <>
            <div className="review-signal-grid">
              <div><VisualMark kind="check" /><strong>Readiness</strong><span>{receipt.readiness.filter(item => item.outcome === "passed").length} / {(receipt.intent.requirements ?? []).length} required checks reported passed</span></div>
              <div><VisualMark kind="target" /><strong>Provider effects</strong><span>{effects.length ? `${effects.length} resolved effects` : receipt.previews.length && receipt.previews.every(item => item.no_changes) ? "No changes confirmed" : "No resolved effects"}</span></div>
              <div><VisualMark kind="control" /><strong>Plan binding</strong><span>{expired && ["ready", "approved"].includes(review.state) ? "Expired · prepare again" : complete ? "Readiness and coverage complete" : "Readiness or coverage incomplete"}</span></div>
            </div>
            <div className="review-intent-grid">
              <div><Box variant="awsui-key-label">Valid until</Box>{Number.isFinite(Date.parse(review.expires_at ?? "")) ?
                new Date(review.expires_at!).toLocaleString() : "Unavailable"}{expired && <Status value="expired" />}</div>
              <div><Box variant="awsui-key-label">Change policy</Box>{receipt.intent.allow_removals ? "Removals allowed" : "Removals blocked"}; {receipt.intent.allow_replacements ? "replacements allowed" : "replacements blocked"}</div>
              <div><Box variant="awsui-key-label">Executor</Box><Ref value={receipt.intent.target.principal_ref} /></div>
            </div>
            <ExpandableSection headerText="Readiness checks"><Table header={<Header variant="h3">Readiness checks</Header>} items={receipt.readiness}
              empty={<Empty>{receipt.intent.requirements?.length ? "Required readiness reports are missing." : "This intent declares no prerequisite readiness checks."}</Empty>}
              columnDefinitions={[{ id: "check", header: "Check", cell: item => item.check_id },
                { id: "outcome", header: "Outcome", cell: item => <Status value={item.outcome} /> },
                { id: "time", header: "Observed", cell: item => new Date(item.observed_at).toLocaleString() }]} /></ExpandableSection>
            <ExpandableSection headerText="Provider effects"><Table header={<Header variant="h3">Provider effects</Header>} items={effects}
              empty={<Empty>{receipt.previews.length > 0 && receipt.previews.every(item => item.no_changes) ? "Provider confirmed no changes." : "No resolved effects."}</Empty>}
              columnDefinitions={[{ id: "resource", header: "Resource", cell: item => item.resource_ref },
                { id: "action", header: "Action", cell: item => item.action },
                { id: "replacement", header: "Replacement", cell: item => item.replacement ? "Yes" : "No" }]} /></ExpandableSection>
            {receipt.previews.some(item => item.coverage_gaps.length) && <Alert type="error">Coverage gaps: {receipt.previews.flatMap(item => item.coverage_gaps).join(", ")}</Alert>}
            <ExpandableSection headerText="Prepared operation"><SpaceBetween size="s">
              {receipt.previews.map(item => <Ref key={item.execution_ref} value={item.execution_ref} />)}
            </SpaceBetween></ExpandableSection>
            <ExpandableSection headerText="Deployment setup and contracts"><div className="execution-related"><HarnessLink harness="iam">Executor identity</HarnessLink><HarnessLink harness="deployment">Intent and provider ports</HarnessLink></div><pre>{JSON.stringify(receipt.intent, null, 2)}</pre></ExpandableSection>
          </> : <Empty>Readiness and effects appear after preparation succeeds. No application changes have been executed.</Empty>}
        </SpaceBetween>
      </Container>
      <Alert type="info" header="Separation of duties">The profile file (hardening.toml) sets it at deploy. When it is on, the Operator who prepared this plan cannot approve it; a second Operator approves. The demo profile turns it off, so the preparing Operator approves.</Alert>
      <PlanCheck review={review} applicationRef={applicationRef} />
      {review.state === "approved" && <Alert type="success">Exact plan approved. Run it on the Hook-up flow tab before the plan expires.</Alert>}
    </SpaceBetween> : null;
  const hookupPanel = review ? <SpaceBetween size="l">
    <ExecutionRoute certified={reviewedCandidate?.state === "certified"} nominated={Boolean(selectedNomination)} reviewState={review.state}
      prepared={Boolean(review.plan_digest && receipt)} expired={expired} context={<span>Review <CompactReference value={review.review_ref} /></span>} />
    <Container header={<Header variant="h2" description="Runs the approved exact plan through the deployment gates, then polls until verification is recorded. The same plan digest runs; nothing is re-planned here."
      actions={<Button variant="primary" disabled={review.state !== "approved" || expired || !canExecute || !complete || busy || requiresFreshPlan}
        loading={action.isPending && action.variables === "execute"} onClick={() => startOperation("execute")}>Execute approved plan</Button>}>Hook-up flow</Header>}>
      <SpaceBetween size="m">
        <Facts label="Hook-up flow binding" items={[
          { label: "Phase", value: <Status value={reviewState ?? "unknown"} /> },
          { label: "Exact plan", value: <CompactReference value={review.plan_digest} /> },
          { label: "Valid until", value: Number.isFinite(Date.parse(review.expires_at ?? "")) ? new Date(review.expires_at!).toLocaleString() : "Unavailable" },
        ]} />
        {review.state === "executing" && <Box color="text-body-secondary">Executing. This page checks the review every 3 seconds until verification is recorded.</Box>}
        {review.failure && <Alert type="error">{review.failure}</Alert>}
        {review.state === "verified" && <Alert type="success">Promotion verified. The deployment record contains the applied candidate and verification evidence. Inspect current runtime observations from Dashboards.</Alert>}
        {review.state !== "approved" && review.state !== "executing" && review.state !== "verified" && <Box color="text-body-secondary">Approve the exact plan first on the Exact plan and approval tab.</Box>}
      </SpaceBetween>
    </Container>
  </SpaceBetween> : <Empty>Select an approved deployment review to run its hook-up flow.</Empty>;
  const nominationRows = <Table items={nominations.slice().sort((a, b) => Date.parse(b.nominated_at) - Date.parse(a.nominated_at))} trackBy="nomination_ref" wrapLines ariaLabels={{ tableLabel: "Nominated for execution" }}
    loading={nominationQuery.isLoading} empty={<Empty>Ask a Builder to nominate a signed CI candidate for this target.</Empty>}
    columnDefinitions={[
      { id: "candidate", header: "Candidate", minWidth: 200, cell: item => <Button variant="link" disabled={busy} onClick={() => selectNomination(item, lifecycle === "retiring" ? "retiring" : "nominated")}>Inspect {shortReference(item.candidate_ref)}</Button> },
      { id: "version", header: "Version / gates", minWidth: 165, cell: item => <div className="execution-tags"><Badge>{item.version ? `Nomination v${item.version}` : "Version not recorded"}</Badge>{candidates.find(candidate => candidate.candidate_ref === item.candidate_ref) ? <Status value={candidates.find(candidate => candidate.candidate_ref === item.candidate_ref)!.state} /> : <span>Certification record unavailable</span>}</div> },
      { id: "target", header: "Target", minWidth: 165, cell: item => <CompactReference value={item.target_ref} /> },
      { id: "actor", header: "Nominated by", minWidth: 190, cell: item => <><CompactReference value={item.nominated_by_ref} /><small className="execution-small">{new Date(item.nominated_at).toLocaleString()}</small></> },
      { id: "source", header: "Source", minWidth: 180, cell: item => <CompactReference value={candidates.find(candidate => candidate.candidate_ref === item.candidate_ref)?.source_revision} /> },
    ]} />;
  return <SpaceBetween size="l">
    <ErrorMessage error={candidateQuery.error ?? targetsQuery.error ?? reviewsQuery.error ?? nominationQuery.error ?? action.error}
      retry={() => { void candidateQuery.refetch(); void targetsQuery.refetch(); void reviewsQuery.refetch(); void nominationQuery.refetch(); }} />
    {action.isPending && <Alert type="info">{action.variables === "prepare" ? "Preparing the exact plan and readiness evidence…" : action.variables === "approve" ? "Recording approval for this exact plan…" : "Dispatching the approved plan…"}</Alert>}
    {requiresFreshPlan && <Alert type="warning">This deployment plan changed. Prepare a fresh exact plan before approving or executing again.</Alert>}
    {retirement.isSuccess && <Alert type="success">Nomination retired. Its candidate, deployment history and running resources remain under their existing owners.</Alert>}
    <div className="execution-lifecycle-summary" aria-label="Execution lifecycle summary">
      <span><VisualMark kind="agent" /><strong>{nominations.length}</strong> nominated</span>
      <span><VisualMark kind="route" /><strong>{reviews.filter(item => item.state === "executing" || item.state === "preparing").length}</strong> in progress</span>
      <span><VisualMark kind="check" /><strong>{reviews.filter(item => item.state === "verified").length}</strong> verified</span>
      <span><VisualMark kind="control" /><strong>{retiredNominations.length}</strong> withdrawn</span>
    </div>
    <Tabs ariaLabel="Lifecycle stages" activeTabId={lifecycle} onChange={({ detail }) => {
      const current = new URL(window.location.href);
      if (busy || current.pathname.replace(/\/+$/, "") !== "/execute") return;
      const nextSearch = executionTabSearch(current.search, detail.activeTabId);
      if (new URLSearchParams(current.search).toString() === nextSearch) return;
      navigate({ pathname: "/execute", search: nextSearch, hash: current.hash });
    }}
      i18nStrings={{ scrollLeftAriaLabel: "Show previous execution phases", scrollRightAriaLabel: "Show next execution phases" }} tabs={[
      { id: "nominated", label: executionTabs.nominated, content: <SpaceBetween size="l">
        <Container header={<Header variant="h2" counter={`(${nominations.length})`} actions={<Popover header="Nominated candidates" dismissButton triggerType="custom" content="Signed CI candidates handed off by Builders. Inspect a nomination, its certified source and controls, then prepare an exact deployment plan. Approval and execution belong to Operators."><Button variant="icon" iconName="status-info" ariaLabel="What is in nominated candidates?" /></Popover>}>Nominated for execution</Header>}>{nominationRows}</Container>
        {promotionPanel}
        {candidate && <div className="execution-related"><Button disabled={!canRetire || busy || !preparationNomination} onClick={() => preparationNomination && selectNomination(preparationNomination, "retiring")}>Review retirement</Button><HarnessLink harness="ci">Certified CI gates</HarnessLink></div>}
        {!!reviews.length && <Select ariaLabel="Deployment review" disabled={busy}
          selectedOption={review ? { value: review.review_ref, label: review.review_ref } : null}
          options={reviews.map(item => ({ value: item.review_ref, label: `${item.state}: ${item.review_ref}` }))}
          onChange={({ detail }) => { setChoosing(false); selectReview(detail.selectedOption.value!); }} placeholder="Choose an existing review" />}
        {!!selectedReview && !review && !reviewsQuery.isFetching && !reviewsQuery.error && <Alert type="error">This deployment review is not available in the selected scope. Choose an authorized review or prepare a new plan.</Alert>}
        {reviewPanel}
      </SpaceBetween> },
      { id: "apply", label: executionTabs.apply, content: <SpaceBetween size="l">
        {!!reviews.length && <Select ariaLabel="Deployment review" disabled={busy}
          selectedOption={review ? { value: review.review_ref, label: review.review_ref } : null}
          options={reviews.map(item => ({ value: item.review_ref, label: `${item.state}: ${item.review_ref}` }))}
          onChange={({ detail }) => { setChoosing(false); selectReview(detail.selectedOption.value!); }} placeholder="Choose an existing review" />}
        {!!selectedReview && !review && !reviewsQuery.isFetching && !reviewsQuery.error && <Alert type="error">This deployment review is not available in the selected scope. Choose an authorized review or prepare a new plan.</Alert>}
        {hookupPanel}
      </SpaceBetween> },
      { id: "executing", label: executionTabs.executing, content: <SpaceBetween size="l">
        <PausePanel />
        <Container header={<Header variant="h2" counter={`(${reviews.length})`} actions={<Popover header="Execution records" dismissButton triggerType="custom" content="Prepared, approved, executing, verified and failed deployment reviews. Select a record to see its exact gates, effects, operator actions and immutable evidence."><Button variant="icon" iconName="status-info" ariaLabel="What is in execution records?" /></Popover>}>Deployment tracking</Header>}>
          <Table items={reviews.slice().sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))} trackBy="review_ref" wrapLines loading={reviewsQuery.isLoading} ariaLabels={{ tableLabel: "Deployment tracking" }}
            empty={<Empty>Prepared plans and verified execution appear here. Start with a nominated candidate.</Empty>}
            columnDefinitions={[
              { id: "review", header: "Deployment", minWidth: 200, cell: item => <Button variant="link" disabled={busy} onClick={() => { setChoosing(false); selectReview(item.review_ref, "executing"); }}>Inspect {shortReference(item.review_ref)}</Button> },
              { id: "state", header: "Phase", minWidth: 135, cell: item => <Status value={["ready", "approved"].includes(item.state) && Date.parse(item.expires_at ?? "") <= now ? "expired" : item.state} /> },
              { id: "candidate", header: "Candidate / release", minWidth: 190, cell: item => <><CompactReference value={item.candidate_ref} /><small className="execution-small">{shortReference(candidates.find(candidate => candidate.candidate_ref === item.candidate_ref)?.release_id)}</small></> },
              { id: "gates", header: "Deployment gates", minWidth: 170, cell: item => <Badge color={reviewEvidenceComplete(item) ? "green" : "grey"}>{reviewEvidenceComplete(item) ? "Readiness passed" : item.receipt ? "Needs evidence" : "Preparing"}</Badge> },
              { id: "updated", header: "Updated", minWidth: 190, cell: item => new Date(item.updated_at).toLocaleString() },
            ]} />
        </Container>
        {!!selectedReview && !review && !reviewsQuery.isFetching && !reviewsQuery.error && <Alert type="error">This deployment review is not available in the selected scope. Choose an authorized review or prepare a new plan.</Alert>}
        {review ? <><Box variant="h3">Selected deployment <CompactReference value={review.review_ref} /></Box>
          <ExpandableSection headerText="Execution timeline and evidence"><JobDetail jobRef={review.job_ref} /></ExpandableSection></> :
          <Empty>Select a deployment record for its timeline and immutable evidence. Current fleet observations are in Dashboards.</Empty>}
        <HookupRollback />
      </SpaceBetween> },
      { id: "retiring", label: executionTabs.retiring, content: <SpaceBetween size="l">
        <Container header={<Header variant="h2" description="Withdraw a nomination from the execution queue. Provider teardown is owned by the resource lifecycle adapter.">Review nomination retirement</Header>}>
          {nominationRows}
          {preparationNomination ? retirementForm : <Empty>Select a current nomination to prepare its withdrawal.</Empty>}
        </Container>
        <Container header={<Header variant="h2" counter={`(${retiredNominations.length})`}>Retired nomination history</Header>}>
          <Table items={retiredNominations} trackBy="nomination_ref" wrapLines ariaLabels={{ tableLabel: "Retired nomination history" }} empty={<Empty>No nomination withdrawals are recorded.</Empty>} columnDefinitions={[
            { id: "nomination", header: "Nomination", minWidth: 190, cell: item => <CompactReference value={item.nomination_ref} /> },
            { id: "candidate", header: "Candidate", minWidth: 190, cell: item => <CompactReference value={item.candidate_ref} /> },
            { id: "target", header: "Target", minWidth: 165, cell: item => <CompactReference value={item.target_ref} /> },
            { id: "state", header: "State", minWidth: 135, cell: item => <Status value={item.state} /> },
            { id: "reason", header: "Reason / actor", minWidth: 240, cell: item => <>{item.retirement_reason ?? "No reason recorded"}<small className="execution-small">{shortReference(item.retired_by_ref)}</small></> },
          ]} />
        </Container>
      </SpaceBetween> },
      { id: "observe", label: executionTabs.observe, content: <TelemetryViews readOnly /> },
    ].map(tab => ({ ...tab, disabled: busy && tab.id !== lifecycle }))} />
  </SpaceBetween>;
}

// The Execute plane page: the executor sections with the deploy lifecycle workspace.
export function ExecutePlane() {
  return <div className="execution-visual-surface"><SpaceBetween size="l"><Header variant="h1" description="Review the exact plan, approve it, execute it, and inspect the evidence.">Agent execution</Header>
    <div className="execution-workspace-links"><RouterLink to="/dashboard?dashboard=fleet">Inspect fleet architecture</RouterLink><RouterLink to="/observability">Inspect resource events and evidence</RouterLink></div>
    <ExecutorSections lifecycle={<DeploymentWorkspace />} />
  </SpaceBetween></div>;
}

// Releases page: published SDK releases and the scope's agent releases.
export function Releases() {
  const { applicationRef, environmentRef } = useScope();
  const location = useLocation(), navigate = useNavigate();
  const sdk = useQuery({ queryKey: ["releases"], queryFn: api.publishedReleases });
  const agents = useQuery({ queryKey: ["agent-releases"], queryFn: api.agentReleases });
  const rows = agents.data?.filter(item => item.application_ref === applicationRef && item.environment === environmentRef) ?? [];
  const [selectedDeploymentRef, setSelectedDeploymentRef] = useState("");
  const selectedDeployment = rows.find(item => item.deployment_ref === selectedDeploymentRef);
  return <div className="execution-visual-surface"><SpaceBetween size="l"><Header variant="h1" description="Inspect platform packages, deployed agent systems, and platform capabilities.">Releases</Header>
    <Tabs activeTabId={releaseTab(location.search)} onChange={({ detail }) => {
      navigate({ pathname: location.pathname, search: releaseTabSearch(location.search, detail.activeTabId), hash: location.hash }, { replace: true });
    }} i18nStrings={{ scrollLeftAriaLabel: "Show previous release views", scrollRightAriaLabel: "Show next release views" }} tabs={[
      { id: "platform", label: "AIGP platform", content: <SpaceBetween size="l">
        <ErrorMessage error={sdk.error} retry={() => { void sdk.refetch(); }} />
        {!sdk.isLoading && !sdk.error && !sdk.data?.length && <Empty>No SDK releases are published for this adopter.</Empty>}
        {sdk.data?.map(item => <Container key={item.version} header={<Header variant="h2">AIGP {item.version}</Header>}>
          <SpaceBetween size="m">
            <div className="platform-package-set" aria-label={`AIGP ${item.version} package set`}>{item.distributions.map(name =>
              <div className="platform-package" key={name}><VisualMark kind="package" /><div><strong>{name === "aigp-agentic-harness" ? "Core runtime" : name === "aigp-agentic-harness-delivery" ? "Delivery" : name === "aigp-agentic-harness-testing" ? "Testing" : "Package"}</strong><code>{name}</code><span>Version {item.version}</span></div></div>)}</div>
            <Lineage refs={[{ label: "Version", value: item.version }, { label: "Source", value: item.source_revision },
              { label: "Signature", value: item.signature_ref }]} />
            <div className="package-install"><strong>Install the pinned package set</strong><pre>{`uv add ${item.distributions.map(name => `${name}==${item.version}`).join(" ")}`}</pre><Ref value={item.registry} /></div>
            <ExpandableSection headerText="Registry access and release evidence"><SpaceBetween size="s">
              <p>Install from your organization's private package registry with its reader role. Browser sign-in does not grant package download credentials.</p>
              {item.evidence_refs.length ? item.evidence_refs.map(ref => <Ref value={ref} key={ref} />) : <Box color="text-body-secondary">No additional release evidence references are registered.</Box>}
            </SpaceBetween></ExpandableSection>
            <ExpandableSection headerText="Registered deployments with this source revision">
              <SpaceBetween size="s">
                {sourceLinkedDeployments(item.source_revision, rows).map(row => <div key={row.deployment_ref}><Ref value={row.system_ref} /><Status value={row.deployment_status} /><Ref value={row.deployment_ref} /></div>)}
                {!sourceLinkedDeployments(item.source_revision, rows).length && <Empty>No registered deployment has this exact source revision. SDK package adoption requires an adopter's explicit version binding.</Empty>}
                <RouterLink to="/dashboard">Inspect currently registered systems</RouterLink>
              </SpaceBetween>
            </ExpandableSection>
            <div className="execution-related"><HarnessLink harness="core">Core contracts</HarnessLink><HarnessLink harness="testing">Testing fixtures</HarnessLink><HarnessLink harness="deployment">Adopter deployment ports</HarnessLink></div>
          </SpaceBetween>
        </Container>)}
      </SpaceBetween> },
      { id: "agents", label: "Deployed agents", content: <SpaceBetween size="l">
        <ErrorMessage error={agents.error} retry={() => { void agents.refetch(); }} />
        <Box variant="small" color="text-body-secondary">Verified is deployment evidence, not live status.</Box>
        {!!rows.length && <section className="agent-release-overview" aria-label="Agent release history overview">
          <div className="agent-release-heading"><VisualMark kind="agent" /><div><h2>Agent deployment history</h2><span>{rows.filter(item => item.deployment_status === "current").length} current · {rows.filter(item => item.deployment_status === "superseded").length} superseded</span></div></div>
          <ol className="agent-release-timeline">{rows.slice().sort((a, b) => Date.parse(b.verified_at) - Date.parse(a.verified_at)).map(item =>
            <li key={item.deployment_ref} data-current={item.deployment_status === "current"}>
              <span className="agent-release-node" aria-hidden="true"><VisualMark kind={item.deployment_status === "current" ? "check" : "package"} /></span>
              <div><button className="release-inspect-button" type="button" aria-pressed={selectedDeploymentRef === item.deployment_ref} onClick={() => setSelectedDeploymentRef(item.deployment_ref)}><CompactReference value={item.system_ref} /></button><span>Release <CompactReference value={item.release_id} /> · {item.setup_snapshot ? `system version ${item.setup_snapshot.version}` : "certified system snapshot not recorded"}</span></div>
              <div><Status value={item.deployment_status} /><time dateTime={item.verified_at}>{new Date(item.verified_at).toLocaleString()}</time></div>
            </li>)}</ol>
          <div className="execution-related"><HarnessLink harness="cd">Promotion and lineage</HarnessLink><HarnessLink harness="health">Verification contracts</HarnessLink></div>
        </section>}
        {selectedDeployment && <Container header={<Header variant="h2" actions={<Button onClick={() => setSelectedDeploymentRef("")}>Close release details</Button>}>Selected agent release</Header>}>
          <Facts label="Selected release deployment" items={[
            { label: "System", value: <Ref value={selectedDeployment.system_ref} /> },
            { label: "Deployment", value: <Status value={selectedDeployment.deployment_status} /> },
            { label: "Runtime", value: <><Status value={selectedDeployment.runtime_status} /><span>Telemetry {selectedDeployment.telemetry_status}</span></> },
            { label: "Accountable owner", value: selectedDeployment.delivery_setup_snapshot?.owner_ref ?? "No certified delivery owner recorded" },
            { label: "Observed runtime owner", value: selectedDeployment.runtime_owner_ref ?? "No runtime owner observation recorded" },
            { label: "Use case", value: selectedDeployment.delivery_setup_snapshot?.use_case ?? "No certified use case recorded" },
            { label: "Certified SDK selection", value: <Ref value={selectedDeployment.delivery_setup_snapshot?.sdk_ref} /> },
            { label: "Environment", value: <Ref value={selectedDeployment.environment} /> },
            { label: "Release", value: <Ref value={selectedDeployment.release_id} /> },
          ]} />
          <FleetDetails item={selectedDeployment} />
          <RouterLink to={`/execute?review=${encodeURIComponent(selectedDeployment.review_ref)}`}>Inspect the deployment review</RouterLink>
        </Container>}
        <Table header={<Header variant="h2">Agent releases</Header>} trackBy="deployment_ref" items={rows}
          loading={agents.isLoading} wrapLines empty={<Empty>No verified agent releases exist in this environment.</Empty>}
          columnDefinitions={[
            { id: "system", header: "System", cell: item => <><Ref value={item.system_ref} /><div>{item.agent_refs.join(", ") || "Snapshot unavailable"}</div></> },
            { id: "status", header: "Deployment", cell: item => <Status value={item.deployment_status} /> },
            { id: "version", header: "Version / release", cell: item => <>{item.setup_snapshot && <div>System version {item.setup_snapshot.version}</div>}<Ref value={item.release_id} /></> },
            { id: "source", header: "Source", cell: item => <Ref value={item.source_revision} /> },
            { id: "where", header: "Environment", cell: item => <Ref value={item.environment} /> },
            { id: "who", header: "Deployed by", cell: item => <Ref value={item.deployed_by_ref} /> },
            { id: "when", header: "Verified", cell: item => new Date(item.verified_at).toLocaleString() },
            { id: "details", header: "Lineage", cell: item => <FleetDetails item={item} /> },
          ]} />
      </SpaceBetween> },
      { id: "harnesses", label: "Capabilities", content: <HarnessExplorer /> },
    ]} />
  </SpaceBetween></div>;
}
