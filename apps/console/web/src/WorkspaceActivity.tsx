import { useContext, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Alert, Box, Button, ColumnLayout, Container, Header, SpaceBetween, Table } from "@cloudscape-design/components";
import * as api from "./api";
import { useSession } from "./session";
import { Empty, ErrorMessage, JobTimeline, Ref, Status, useNow, usePermission, useScope } from "./ui";
import { UseCasesContext } from "./UseCases";

export function RecentWorkAndHandoffs() {
  const scope = useScope(), now = useNow();
  const { principal, onSelect } = useContext(UseCasesContext);
  const authority = JSON.stringify([principal?.subject, principal?.actions, principal?.scope_refs, principal?.action_scope_refs]);
  const canBuild = usePermission("build:read"), canExecute = usePermission("execute:read"),
    canControl = usePermission("control:read");
  const jobs = useQuery({ queryKey: ["jobs", authority], queryFn: api.jobs, enabled: canBuild || canExecute || canControl, refetchInterval: 5000 });
  const reviews = useQuery({ queryKey: ["deployment-reviews", authority], queryFn: api.deploymentReviews, enabled: canExecute, refetchInterval: 5000 });
  const candidates = useQuery({ queryKey: ["candidates", scope.applicationRef, authority], queryFn: () => api.candidates(scope.applicationRef), enabled: canBuild, refetchInterval: 5000 });
  const pending = reviews.data?.filter(item => item.application_ref === scope.applicationRef && item.environment === scope.environmentRef &&
    ["ready", "approved"].includes(item.state) && Date.parse(item.expires_at ?? "") > now)
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)) ?? [];
  const certified = candidates.data?.filter(item => item.state === "certified")
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at)) ?? [];
  const reviewJobs = new Set(reviews.data?.filter(item => item.application_ref === scope.applicationRef && item.environment === scope.environmentRef).map(item => item.job_ref));
  const work = jobs.data?.filter(item => ([scope.applicationRef, scope.ref].includes(item.scope_ref) || reviewJobs.has(item.job_ref)) &&
    (["ci", "build-validation", "local-test"].includes(item.kind) ? canBuild : item.kind.startsWith("control") ? canControl : canExecute))
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)).slice(0, 10) ?? [];
  return <SpaceBetween size="l">
    <Header variant="h2">Recent work and pending handoffs</Header>
    <ErrorMessage error={jobs.error ?? reviews.error ?? candidates.error} retry={() => {
      if (canBuild || canExecute || canControl) void jobs.refetch();
      if (canExecute) void reviews.refetch();
      if (canBuild) void candidates.refetch();
    }} />
    {(canExecute || canBuild) && <ColumnLayout columns={2}>
      {canExecute && <section className="overview-column" aria-label="Pending deployment reviews">
        <Header variant="h3" counter={`(${pending.length})`}>Pending deployment reviews</Header>
        {pending.slice(0, 2).map(item => <Link className="summary-entry" key={item.review_ref} onClick={() => onSelect(scope.ref)} to={`/execute?review=${encodeURIComponent(item.review_ref)}`}>
          <Status value={item.state} /><Ref value={item.review_ref} /><span>Target <Ref value={item.target_ref} /></span>
        </Link>)}
        {!pending.length && <Empty>No unexpired deployment reviews need attention.</Empty>}
        {!!pending.length && <Link onClick={() => onSelect(scope.ref)} to="/execute">Open execution workspace</Link>}
      </section>}
      {canBuild && <section className="overview-column" aria-label="Certified candidates">
        <Header variant="h3" counter={`(${certified.length})`}>Certified candidates</Header>
        {certified.slice(0, 2).map(item => <details className="summary-entry" key={item.candidate_ref}>
          <summary><Status value={item.state} /><strong>{item.system_ref}</strong><Ref value={item.candidate_ref} /></summary>
          <div className="summary-details"><span>Source <Ref value={item.source_revision} /></span>
            <span>Controls <Ref value={item.control_profile_ref} /></span><span>Signature <Ref value={item.signature_ref} /></span></div>
        </details>)}
        {!certified.length && <Empty>Submit a system to CI in Build to produce the first certified candidate.</Empty>}
        {!!certified.length && <Link onClick={() => onSelect(scope.ref)} to="/build">Open build workspace</Link>}
      </section>}
    </ColumnLayout>}
    <Table header={<Header variant="h3" description="The ten most recent tasks in this authorized workspace.">Recent work</Header>}
      trackBy="job_ref" items={work} loading={jobs.isLoading}
      empty={<Empty>No work has been requested in this scope.</Empty>}
      columnDefinitions={[
        { id: "kind", header: "Task", cell: item => item.kind },
        { id: "state", header: "Status", cell: item => <Status value={item.state} /> },
        { id: "updated", header: "Updated", cell: item => new Date(item.updated_at).toLocaleString() },
        { id: "details", header: "Evidence", cell: item => <JobTimeline jobRef={item.job_ref} /> },
      ]} />
  </SpaceBetween>;
}

export function Retention() {
  const canAdmin = usePermission("retention:manage"), session = useSession(), queryClient = useQueryClient();
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [open, setOpen] = useState(false), [requiresFreshPreview, setRequiresFreshPreview] = useState(false);
  const preview = useQuery({ queryKey: ["retention"], queryFn: api.retentionPreview, enabled: canAdmin && open });
  const action = useMutation({ mutationFn: (origin: { previewDigest: string; isCurrentSession: () => boolean; href: string; historyKey: unknown }) => {
    if (!origin.isCurrentSession()) throw new Error("Your session changed. Review a fresh cleanup preview.");
    if (!preview.data || preview.isFetching || preview.error || requiresFreshPreview) throw new Error("Inspect a fresh cleanup preview first.");
    return api.applyRetention(origin.previewDigest);
  }, onSuccess: async (result, origin) => {
    const current = mounted.current && origin.isCurrentSession() && origin.href === window.location.href
      && origin.historyKey === window.history.state?.key;
    if (current) queryClient.setQueryData(["retention"], result);
    await Promise.all([queryClient.invalidateQueries({ queryKey: ["candidates"] }),
      queryClient.invalidateQueries({ queryKey: ["build-candidates"] }),
      queryClient.invalidateQueries({ queryKey: ["execution-candidates"] }),
      queryClient.invalidateQueries({ queryKey: ["deployment-reviews"] }),
      ...(!current ? [queryClient.invalidateQueries({ queryKey: ["retention"] })] : [])]);
  }, onError: error => {
    if (error instanceof api.ApiError && error.status === 409) setRequiresFreshPreview(true);
  } });
  async function refreshPreview() {
    const result = await preview.refetch();
    if (!result.isError) { setRequiresFreshPreview(false); action.reset(); }
  }
  if (!canAdmin) return null;
  const unused = preview.data?.items.filter(item => item.disposition === "archive") ?? [];
  return <SpaceBetween size="m">
    <Header variant="h2" description="Inspect dependencies before archiving unused board entries.">Workspace maintenance</Header>
    <Button disabled={action.isPending} onClick={() => { setOpen(!open); if (!open) action.reset(); }}>
      {open ? "Close cleanup preview" : "Review unused entries"}
    </Button>
    {open && <Container header={<Header variant="h3" actions={<Button
      disabled={!unused.length || action.isPending || preview.isFetching || Boolean(preview.error) || requiresFreshPreview}
      loading={action.isPending} onClick={() => {
        if (preview.data) action.mutate({ previewDigest: preview.data.preview_digest, isCurrentSession: session.isCurrentSession,
          href: window.location.href, historyKey: window.history.state?.key });
      }}>Remove unused entries</Button>}>Dependency-safe cleanup</Header>}>
      <SpaceBetween size="m">
        <ErrorMessage error={preview.error ?? action.error} retry={action.isPending ? undefined : () => { void refreshPreview(); }} />
        {requiresFreshPreview && <Alert type="warning">Cleanup dependencies changed. Retry to review a fresh preview before removing entries.</Alert>}
        <Box color="text-body-secondary">Referenced deployments, nominations, approvals, and lineage are protected. Archives preserve the original records and evidence.</Box>
        <Table items={preview.data?.items ?? []} loading={preview.isLoading} trackBy="ref" empty={<Empty>No entries require cleanup.</Empty>}
          columnDefinitions={[
            { id: "ref", header: "Entry", cell: item => <Ref value={item.ref} /> },
            { id: "action", header: "Action", cell: item => item.disposition },
            { id: "why", header: "Dependency check", cell: item => item.reasons.join(", ") || "Unused" },
          ]} />
        {action.isSuccess && <Alert type="success">Unused entries removed. Referenced history is preserved.</Alert>}
      </SpaceBetween>
    </Container>}
  </SpaceBetween>;
}
