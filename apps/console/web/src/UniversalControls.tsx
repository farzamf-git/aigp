// Universal controls (prototype Console › Control › Universal controls): one typed tab per control, with tables,
// monospace ARNs and validation badges, and next to them the JSON view and editor of the same value.
// Enforce publishes edited profile bindings (draft then activate on the head edited on); owner configurations are
// recorded through the existing guarded PUT. The bundle head is published state and is read only here.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Box, Button, ExpandableSection, FormField, Header, SpaceBetween, Table, Tabs, Textarea } from "@cloudscape-design/components";
import * as api from "./api";
import * as controller from "./controllerApi";
import { profileVersions } from "./controllerModel";
import { OwnerBadge, ownedBy, useValueOwner } from "./OwnerBadge";
import { Empty, ErrorMessage, Ref, usePermission } from "./ui";
import {
  MAX_ARN_CHECKS, UNIVERSAL_TABS, applyProposal, arnFormatValid, contentValue, entryFor, headValue, looksLikeArn, rows, tabEdit, tabValue, valueText, type Row, type UniversalTab,
} from "./universalControlsModel";
import type * as Wire from "./contracts.generated";

type Checks = Map<string, Wire.ArnCheck> | undefined;
import { AgentProposal } from "./AgentProposal";
import { policyDrafting } from "./controllerApi";
import "./UniversalControls.css";

function Value({ value, checks }: { value: unknown; checks: Checks }) {
  if (looksLikeArn(value)) return <span className="universal-arn"><Ref value={value} /><ArnBadges arn={value} check={checks?.get(value)} /></span>;
  if (typeof value === "string" && /[:@]/.test(value)) return <Ref value={value} />;
  return <>{valueText(value)}</>;
}
function ArnBadges({ arn, check }: { arn: string; check?: Wire.ArnCheck }) {
  return <span className="universal-badges" title={check?.reason ?? undefined}>
    {arnFormatValid(arn) ? <Badge color="green">Format valid</Badge> : <Badge color="red">Format invalid</Badge>}
    {check?.status === "exists" ? <Badge color="green">Exists in this Region</Badge>
      : check?.status === "missing" ? <Badge color="red">Missing</Badge>
      : <Badge color="grey">{check?.reason ? `Not checked: ${check.reason}` : "Region and existence not checked"}</Badge>}
  </span>;
}
function RowsTable({ title, description, items, empty, checks }: { title: string; description?: string; items: Row[]; empty: string; checks?: Checks }) {
  return <Table variant="embedded" header={<Header variant="h3" description={description}>{title}</Header>} items={items} wrapLines
    columnDefinitions={[
      { id: "path", header: "Setting", cell: item => <code className="reference">{item.path || "value"}</code>, width: 260 },
      { id: "value", header: "Value", cell: item => <Value value={item.value} checks={checks} /> },
    ]} empty={<Empty>{empty}</Empty>} />;
}

function ControlTab({ tab, scope, active, profiles, head, content, projection, onEditing }: {
  tab: UniversalTab; scope: string; active: api.ControlProfile | undefined; profiles: api.ControlProfile[];
  head: Awaited<ReturnType<typeof controller.bundleHead>> | undefined; content: Wire.BundleContent | null | undefined;
  projection: api.ControlConfigurationProjection | undefined; onEditing: (editing: boolean) => void;
}) {
  const client = useQueryClient(), canActivate = usePermission("control:activate"), canManage = usePermission("governance:manage");
  const owner = useValueOwner(tab.owner ?? "hub"), entries = projection?.entries ?? [];
  const current = tabValue(tab, active, entries), currentText = JSON.stringify(current, null, 2);
  const [text, setText] = useState<string>(), [editedOn, setEditedOn] = useState<number>(), [notice, setNotice] = useState("");
  const edit = text === undefined ? undefined : tabEdit(text, tab, current, entries);
  const shown = edit?.value ?? current, published = headValue(tab, head), bundled = contentValue(tab, content);
  const canProfile = canActivate && ownedBy(owner, "Control") && !!active, canConfigure = canManage;
  const blocked = edit && !edit.error ? (edit.profileChanged && !canProfile ? "You cannot enforce profile bindings in this tab."
    : edit.configurations.length && !canConfigure ? "You cannot record owner configuration." : "") : "";
  const reset = () => { setText(undefined); setEditedOn(undefined); onEditing(false); };
  const save = useMutation({
    mutationFn: async () => {
      const done: string[] = [];
      if (edit!.profileChanged) {
        const version = Math.max(...profiles.filter(item => item.profile_id === active!.profile_id).map(item => item.version)) + 1;
        const activation = await controller.enforce({ ...active!, ...edit!.value!.profile, version } as api.ControlProfile, editedOn ?? head?.version ?? 0);
        done.push(`Enforced ${activation.profile_ref}.`);
      }
      for (const capability of edit!.configurations) {
        const entry = entryFor(entries, capability)!;
        await api.saveControlConfiguration(scope, capability, { expected_version: entry.version, expected_governance_digest: projection!.governance_digest, configuration: edit!.value!.configuration[capability]! });
        done.push(`Recorded ${entry.label.toLowerCase()} configuration for certification.`);
      }
      return done.join(" ");
    },
    onSuccess: message => { reset(); setNotice(message); },
    onSettled: () => Promise.all(["control-profiles", "control-activation", "control-bundle-head", "control-events", "control-configurations"].map(key => client.invalidateQueries({ queryKey: [key, scope] }))),
  });
  const moved = save.error instanceof api.ApiError && save.error.status === 409;
  const editable = tab.profile.length > 0 || Object.keys(current.configuration).length > 0;
  const arns = [...rows(shown, ""), ...rows(published ?? {}, "head"), ...rows(bundled ?? {}, "content")].filter(item => looksLikeArn(item.value));
  const checked = [...new Set(arns.map(item => item.value as string))].slice(0, MAX_ARN_CHECKS);
  const arnChecks = useQuery({ queryKey: ["arn-checks", ...checked], queryFn: () => controller.arnChecks(checked), enabled: checked.length > 0, staleTime: 60_000 });
  const checks: Checks = arnChecks.data ? new Map(arnChecks.data.map(item => [item.arn, item])) : undefined;
  return <SpaceBetween size="m">
    <div className="universal-tab-head"><OwnerBadge owner={owner} />{head ? <Badge color="grey">Hub bundle version {head.version}</Badge> : <Badge color="grey">No bundle published</Badge>}</div>
    {!!notice && <Alert type="success">{notice}</Alert>}
    {save.error && <Alert type="error" action={moved ? <Button onClick={() => { reset(); save.reset(); }}>Reload controls</Button> : undefined}>{save.error.message}</Alert>}
    {editable && <AgentProposal title="Policy Drafting" description={`Drafts ${tab.title.toLowerCase()} text within the control schema. Apply puts the draft in the editor; you review it, then Enforce.`}
      disabled={save.isPending || (!canProfile && !canConfigure)} ask={question => policyDrafting(scope, `${tab.title} control: ${question}`)} applyLabel="Apply to the editor"
      onApply={proposal => {
        const { value, unmapped } = applyProposal(tab, edit?.value ?? current, proposal.proposed_configuration);
        setEditedOn(previous => previous ?? head?.version ?? 0); setText(JSON.stringify(value, null, 2)); setNotice(""); save.reset(); onEditing(true);
        return `The draft is in the editor. Review it, then Enforce.${unmapped.length ? ` Not part of this tab, so not applied: ${unmapped.join(", ")}.` : ""}`;
      }} />}
    <div className="universal-studio">
      <div className="universal-typed">
        {tab.profile.length > 0 && <RowsTable title="Profile bindings" description="Bound on the active control profile. Enforce publishes a new profile version."
          items={rows(shown.profile)} empty="No profile bindings." checks={checks} />}
        {tab.configurations.map(capability => {
          const entry = entryFor(entries, capability);
          if (!entry) return <Box key={capability} color="text-body-secondary">The {capability} owner configuration is not registered in this API.</Box>;
          const value = shown.configuration[capability];
          return <RowsTable key={capability} title={`${entry.label} configuration`} description={`${entry.schema_name} · ${value ? "recorded for certification, provider application not asserted" : "not configured"}`}
            items={value ? rows(value) : []} empty="Not configured. Missing values are not defaults." checks={checks} />;
        })}
        {tab.head.length > 0 && <RowsTable title={head ? `Published bundle head · version ${head.version}` : "Published bundle head"} description="Signed and published. Read only here."
          items={published ? rows(published) : []} empty="No bundle is published in this scope." checks={checks} />}
        {!!tab.content?.length && <RowsTable title={content ? `Published bundle content · version ${content.bundle.version}` : "Published bundle content"} description="The signed bundle and catalog the head pins, checked against its pins. Read only here."
          items={bundled ? rows(bundled) : []} empty="No bundle is published in this scope." checks={checks} />}
        {arnChecks.error && <Alert type="warning">ARN existence could not be checked: {arnChecks.error.message}</Alert>}
        {arns.length > 0 && <Box variant="small" color="text-body-secondary">ARN format is checked in the Console. Existence is read with one Describe or Get call per ARN in this account and Region; a type the Console has no read grant for shows as not checked.{checked.length < new Set(arns.map(item => item.value)).size ? ` Only the first ${MAX_ARN_CHECKS} ARNs are checked.` : ""}</Box>}
        <Box variant="small" color="text-body-secondary">AWS: {tab.aws}.</Box>
      </div>
      <aside className="universal-json" aria-label={`${tab.title} JSON`}>
        {!editable ? <><Box variant="h3">{tab.title} JSON</Box><Box variant="small" color="text-body-secondary">Nothing in this control is a profile binding or owner configuration, so it is not edited here.</Box></> : <><FormField label={`Edit ${tab.title}`} errorText={edit?.error} description={`The same value as the tables: profile bindings and owner configuration. Editing on bundle head version ${editedOn ?? head?.version ?? 0}.`}>
          <Textarea ariaLabel={`Edit ${tab.title}`} rows={16} value={text ?? currentText} disabled={save.isPending || (!canProfile && !canConfigure)} onChange={({ detail }) => {
            setEditedOn(previous => previous ?? head?.version ?? 0); setText(detail.value); setNotice(""); save.reset(); onEditing(true);
          }} />
        </FormField>
        {!!blocked && <Box color="text-status-error" variant="small">{blocked}</Box>}
        <SpaceBetween direction="horizontal" size="s">
          <Button variant="primary" disabled={!edit?.value || !!blocked || (!edit.profileChanged && !edit.configurations.length) || save.isPending} loading={save.isPending} onClick={() => save.mutate()}>Enforce</Button>
          <Button disabled={text === undefined || save.isPending} onClick={() => { reset(); save.reset(); }}>Discard edit</Button>
        </SpaceBetween>
        <p>Enforce publishes edited profile bindings and records edited owner configuration for fresh certification. Provider resources are not changed here.</p></>}
        {published && <ExpandableSection defaultExpanded={!editable} headerText="Published bundle head JSON (read only)"><pre className="universal-code">{JSON.stringify(published, null, 2)}</pre></ExpandableSection>}
      </aside>
    </div>
  </SpaceBetween>;
}

// The Universal controls tabs for one scope.
export function UniversalControls({ scope }: { scope: string }) {
  const enabled = Boolean(scope);
  const profiles = useQuery({ queryKey: ["control-profiles", scope], queryFn: () => api.controlProfiles(scope), enabled });
  const activation = useQuery({ queryKey: ["control-activation", scope], queryFn: () => api.activeControl(scope), enabled });
  const head = useQuery({ queryKey: ["control-bundle-head", scope], queryFn: () => controller.bundleHead(scope), enabled });
  const content = useQuery({ queryKey: ["control-bundle-content", scope, head.data?.version], queryFn: () => controller.bundleContent(scope), enabled: enabled && !!head.data });
  const configurations = useQuery({ queryKey: ["control-configurations", scope], queryFn: () => api.controlConfigurations(scope), enabled });
  const [tab, setTab] = useState(UNIVERSAL_TABS[0].id), [editing, setEditing] = useState(false);
  const { active } = profileVersions(profiles.data ?? [], activation.data?.profile_ref);
  const loading = profiles.isLoading || activation.isLoading || head.isLoading || configurations.isLoading;
  return <SpaceBetween size="l">
    <ErrorMessage error={profiles.error ?? activation.error ?? head.error ?? content.error ?? configurations.error} />
    {!active && !loading && <Alert type="info">No profile is active in this scope. Profile bindings cannot be enforced until one is active.</Alert>}
    {!loading && <Tabs activeTabId={tab} onChange={({ detail }) => { if (!editing) setTab(detail.activeTabId); }} ariaLabel="Controls"
      i18nStrings={{ scrollLeftAriaLabel: "Show previous controls", scrollRightAriaLabel: "Show next controls" }}
      tabs={UNIVERSAL_TABS.map(item => ({ id: item.id, label: item.title, disabled: editing && item.id !== tab, content: item.id !== tab ? null
        : <ControlTab key={item.id} tab={item} scope={scope} active={active} profiles={profiles.data ?? []} head={head.data} content={content.data} projection={configurations.data} onEditing={setEditing} /> }))} />}
  </SpaceBetween>;
}
