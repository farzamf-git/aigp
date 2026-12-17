// Controller sections (plan WP CON-4, gaps 17 and 58): Overview with history and rollback, Universal and Spoke
// controls, Registry and Candidate reviews. Every write goes through the CTL routes, which re-check the role.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Box, Button, Container, ExpandableSection, FormField, Header, Input, Select, SpaceBetween, Spinner, StatusIndicator, Table, TextFilter } from "@cloudscape-design/components";
import * as api from "./api";
import * as controller from "./controllerApi";
import type * as Wire from "./contracts.generated";
import { addPick, currentPicks, evidenceRows, history, lockedItems, profileVersions, registryRows, rejectLabel, waitingApprovals, type RegistrySort } from "./controllerModel";
import { Empty, ErrorMessage, Ref, Status, usePermission, useScope } from "./ui";
import { UniversalControls } from "./UniversalControls";
import { SpokeControls } from "./SpokeControls";
import { AgentProposal } from "./AgentProposal";

// The Controller sections, one per menu entry.
export type ControllerView = "overview" | "universal" | "spokes" | "registry" | "reviews";

function useControlState(scope: string) {
  const enabled = Boolean(scope);
  return {
    profiles: useQuery({ queryKey: ["control-profiles", scope], queryFn: () => api.controlProfiles(scope), enabled }),
    activation: useQuery({ queryKey: ["control-activation", scope], queryFn: () => api.activeControl(scope), enabled }),
    head: useQuery({ queryKey: ["control-bundle-head", scope], queryFn: () => controller.bundleHead(scope), enabled }),
  };
}
function useRefresh(scope: string) {
  const client = useQueryClient();
  return () => Promise.all(["control-profiles", "control-activation", "control-bundle-head", "control-events", "control-releases"]
    .map(key => client.invalidateQueries({ queryKey: [key, scope] })));
}

function Overview({ scope }: { scope: string }) {
  const { profiles, activation, head } = useControlState(scope), refresh = useRefresh(scope), canActivate = usePermission("control:activate");
  const events = useQuery({ queryKey: ["control-events", scope], queryFn: () => controller.controlEvents(scope), enabled: Boolean(scope) });
  const releases = useQuery({ queryKey: ["control-releases", scope], queryFn: () => controller.releases(scope), enabled: Boolean(scope) });
  const { rollbackTargets } = profileVersions(profiles.data ?? [], activation.data?.profile_ref);
  const rollback = useMutation({ mutationFn: (profile: api.ControlProfile) => controller.rollback(`${profile.profile_id}@${profile.version}`, scope), onSettled: refresh });
  return <SpaceBetween size="l">
    <ErrorMessage error={profiles.error ?? activation.error ?? head.error ?? events.error ?? releases.error ?? rollback.error} />
    <Container header={<Header variant="h2">Every control</Header>}>
      <dl className="control-binding-details">
        <div><dt>Active profile</dt><dd>{activation.data ? <Ref value={activation.data.profile_ref} /> : "No profile is active"}</dd></div>
        <div><dt>Bundle head</dt><dd>{head.data ? `Version ${head.data.version}` : "No bundle published"}</dd></div>
        <div><dt>Waiting approvals</dt><dd>{waitingApprovals(releases.data ?? []).length}</dd></div>
      </dl>
    </Container>
    <Table header={<Header variant="h2" description="Every activation and rollback in this scope, newest first.">History</Header>} items={history(events.data ?? [])} loading={events.isLoading}
      columnDefinitions={[
        { id: "when", header: "When", cell: item => new Date(item.observed_at).toLocaleString() },
        { id: "action", header: "Action", cell: item => <Status value={item.action} /> },
        { id: "profile", header: "Profile", cell: item => <Ref value={item.profile_ref} /> },
        { id: "actor", header: "By", cell: item => <Ref value={item.actor_ref} /> },
      ]} empty={<Empty>No control changes yet.</Empty>} />
    <Table header={<Header variant="h2" description="Roll back to an earlier version; this publishes the next bundle version.">Rollback</Header>} items={rollbackTargets}
      columnDefinitions={[
        { id: "version", header: "Version", cell: item => <Ref value={`${item.profile_id}@${item.version}`} /> },
        { id: "mode", header: "Mode", cell: item => item.mode },
        { id: "action", header: "Action", cell: item => <Button disabled={!canActivate || !activation.data || rollback.isPending} onClick={() => rollback.mutate(item)}>Roll back to version {item.version}</Button> },
      ]} empty={<Empty>No earlier version to roll back to.</Empty>} />
  </SpaceBetween>;
}

const sortOptions: { value: RegistrySort; label: string }[] = [
  { value: "updated_at", label: "Last change" }, { value: "release_ref", label: "Release" }, { value: "stage", label: "Stage" }, { value: "bundle_version", label: "Bundle version" },
];
function ReleaseDetail({ release }: { release: Wire.ReleaseRecord }) {
  return <dl className="control-binding-details">
    {(["release_ref", "candidate_ref", "application_ref", "bundle_digest", "kit_digest", "conformance_report_digest", "signature_ref", "submitted_by_ref", "evidence_approved_by_ref", "approved_by_ref", "reason"] as const)
      .map(key => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{release[key]?.length ? <Ref value={String(release[key])} /> : "None"}</dd></div>)}
    <div><dt>registry records</dt><dd>{Object.keys(release.registry_records).length ? <Ref value={Object.entries(release.registry_records)
      .map(([stage, refs]) => `${stage}: ${Object.values(refs).map(ref => ref.record_id).join(", ")}`).join("; ")} /> : "None"}</dd></div>
  </dl>;
}
// T7.9: each required evidence item green, yellow or red with its cause; the Controller decides.
function EvidenceItems({ release }: { release: Wire.ReleaseRecord }) {
  const rows = evidenceRows(release);
  if (!rows.length) return <Box color="text-status-inactive">No evidence items recorded</Box>;
  return <SpaceBetween size="xxs">{rows.map(item => <div key={item.item_ref}>
    <StatusIndicator type={item.indicator}>{item.item_ref} ({item.kind})</StatusIndicator>
    <Box variant="small" color="text-body-secondary">{item.cause}</Box>
  </div>)}</SpaceBetween>;
}
function Registry({ scope }: { scope: string }) {
  const releases = useQuery({ queryKey: ["control-releases", scope], queryFn: () => controller.releases(scope), enabled: Boolean(scope) });
  const [filter, setFilter] = useState(""), [sort, setSort] = useState<RegistrySort>("updated_at"), [descending, setDescending] = useState(true), [viewed, setViewed] = useState<string>();
  const rows = registryRows(releases.data ?? [], filter, sort, descending), release = rows.find(item => item.release_ref === viewed);
  return <SpaceBetween size="l">
    <ErrorMessage error={releases.error} retry={() => void releases.refetch()} />
    <Table header={<Header variant="h2" counter={`(${rows.length})`}>Registry</Header>} items={rows} loading={releases.isLoading}
      filter={<SpaceBetween direction="horizontal" size="s">
        <TextFilter filteringText={filter} filteringPlaceholder="Filter releases" filteringAriaLabel="Filter releases" onChange={({ detail }) => setFilter(detail.filteringText)} />
        <Select ariaLabel="Sort by" selectedOption={sortOptions.find(item => item.value === sort)!} options={sortOptions} onChange={({ detail }) => setSort(detail.selectedOption.value as RegistrySort)} />
        <Button onClick={() => setDescending(value => !value)}>{descending ? "Descending" : "Ascending"}</Button>
      </SpaceBetween>}
      columnDefinitions={[
        { id: "release", header: "Release", cell: item => <Ref value={item.release_ref} /> },
        { id: "application", header: "Use case", cell: item => <Ref value={item.application_ref} /> },
        { id: "stage", header: "Stage", cell: item => <Status value={item.stage} /> },
        { id: "bundle", header: "Bundle version", cell: item => item.bundle_version },
        { id: "updated", header: "Last change", cell: item => new Date(item.updated_at).toLocaleString() },
        { id: "view", header: "Details", cell: item => <Button variant="inline-link" ariaLabel={`View ${item.release_ref}`} onClick={() => setViewed(item.release_ref)}>View</Button> },
      ]} empty={<Empty>No releases match.</Empty>} />
    {release && <Container header={<Header variant="h2">{release.release_ref}</Header>}><ReleaseDetail release={release} /></Container>}
  </SpaceBetween>;
}

function CandidateReviews({ scope }: { scope: string }) {
  const releases = useQuery({ queryKey: ["control-releases", scope], queryFn: () => controller.releases(scope), enabled: Boolean(scope) });
  const refresh = useRefresh(scope), canActivate = usePermission("control:activate"), [reasons, setReasons] = useState<Record<string, string>>({});
  const decide = useMutation({
    mutationFn: ({ release, decision }: { release: Wire.ReleaseRecord; decision: "evidence" | "approve" | "reject" }) =>
      decision === "evidence" ? controller.approveEvidence(release) : decision === "approve" ? controller.approveRelease(release) : controller.rejectRelease(release, reasons[release.release_ref]!.trim()),
    onSettled: refresh,
  });
  const busy = !canActivate || decide.isPending, waiting = waitingApprovals(releases.data ?? []);
  const [reviewed, setReviewed] = useState(""), target = waiting.find(item => item.release_ref === reviewed) ?? waiting[0];
  return <SpaceBetween size="l">
    <ErrorMessage error={releases.error ?? decide.error} />
    <Table header={<Header variant="h2" description="Each required evidence item shows green, yellow or red. Send back with a reason or accept, then approve or reject the candidate.">Candidate reviews</Header>} items={waiting} loading={releases.isLoading}
      columnDefinitions={[
        { id: "release", header: "Release", cell: item => <ExpandableSection headerText={item.release_ref}><ReleaseDetail release={item} /></ExpandableSection> },
        { id: "evidence", header: "Evidence", cell: item => <SpaceBetween size="xs"><Status value={item.evidence} /><EvidenceItems release={item} /></SpaceBetween> },
        { id: "reason", header: "Reason", cell: item => <Input ariaLabel={`Reason to ${rejectLabel(item).toLowerCase()} ${item.release_ref}`} value={reasons[item.release_ref] ?? ""} disabled={busy} onChange={({ detail }) => setReasons(previous => ({ ...previous, [item.release_ref]: detail.value }))} /> },
        { id: "actions", header: "Decision", cell: item => <SpaceBetween direction="horizontal" size="xs">
          <Button disabled={busy || item.evidence !== "pending"} onClick={() => decide.mutate({ release: item, decision: "evidence" })}>Accept</Button>
          <Button variant="primary" disabled={busy || item.evidence !== "approved"} onClick={() => decide.mutate({ release: item, decision: "approve" })}>Approve</Button>
          <Button disabled={busy || !reasons[item.release_ref]?.trim()} onClick={() => decide.mutate({ release: item, decision: "reject" })}>{rejectLabel(item)}</Button>
        </SpaceBetween> },
      ]} empty={<Empty>No candidate is waiting for review.</Empty>} />
    {target && <SpaceBetween size="s">
      <FormField label="Candidate to review"><Select ariaLabel="Candidate to review" selectedOption={{ value: target.release_ref, label: target.release_ref }}
        options={waiting.map(item => ({ value: item.release_ref, label: item.release_ref }))} onChange={({ detail }) => setReviewed(detail.selectedOption.value!)} /></FormField>
      <AgentProposal key={target.release_ref} title="Evidence Review" description="Checks the candidate's conformance evidence against the bundle and drafts the review. It never approves or rejects."
        disabled={busy} question={`Review the evidence of ${target.release_ref}.`} ask={question => controller.evidenceReview(scope, `${question}\nRelease: ${target.release_ref} (candidate ${target.candidate_ref}, evidence ${target.evidence}).`)}
        onApply={proposal => {
          setReasons(previous => ({ ...previous, [target.release_ref]: [proposal.summary, ...proposal.recommendations].join(" ").slice(0, 1024) }));
          return `The draft review is in the reason for ${target.release_ref}. The decision is still yours.`;
        }} />
    </SpaceBetween>}
  </SpaceBetween>;
}

const titles: Record<ControllerView, { title: string; description: string }> = {
  overview: { title: "Controller overview", description: "Every control, its history, waiting approvals and rollback." },
  universal: { title: "Universal controls", description: "One tab per control. Edit, then Enforce on the bundle head you edited on." },
  spokes: { title: "Spoke controls", description: "Create a spoke, then add to the hub controls. Inherited hub rows stay locked." },
  registry: { title: "Registry", description: "Every release in this scope. View, sort and filter." },
  reviews: { title: "Candidate reviews", description: "Releases waiting for the Controller's decision." },
};
// The Controller screen for one section.
export function ControllerWorkspace({ view }: { view: ControllerView }) {
  const { applicationRef } = useScope();
  return <SpaceBetween size="l">
    <Header variant="h1" description={titles[view].description}>{titles[view].title}</Header>
    {view === "overview" && <Overview scope={applicationRef} />}
    {view === "universal" && <UniversalControls scope={applicationRef} />}
    {view === "spokes" && <SpokeControls />}
    {view === "registry" && <Registry scope={applicationRef} />}
    {view === "reviews" && <CandidateReviews scope={applicationRef} />}
  </SpaceBetween>;
}
