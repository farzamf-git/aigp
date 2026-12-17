// Owner (platform) workspace: users, personas and spokes, identity providers and settings, on the /v1/admin routes.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Box, Button, Container, CopyToClipboard, FormField, Header, Input, Multiselect, Select, SpaceBetween, Table } from "@cloudscape-design/components";
import * as admin from "./adminApi";
import type * as Wire from "./contracts.generated";
import { Empty, ErrorMessage, Status, usePermission } from "./ui";
import { Retention } from "./WorkspaceActivity";
import { personaLabels } from "./navigation/personas";

// Owner (platform) screens (plan WP CON-3). Spoke groups are created by the Control persona; the Owner assigns them.
export type AdminView = "users" | "personas" | "identity" | "settings";

function Users() {
  const canManage = usePermission("identity:manage"), queryClient = useQueryClient();
  const directory = useQuery({ queryKey: ["admin-users"], queryFn: admin.adminUsers });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["admin-users"] });
  const [email, setEmail] = useState(""), [group, setGroup] = useState("");
  const [editing, setEditing] = useState<{ user: Wire.AdminUser; groups: string[] } | null>(null);
  const create = useMutation({ mutationFn: admin.createAdminUser, onSuccess: () => { setEmail(""); void refresh(); } });
  const change = useMutation({ mutationFn: (edit: { user: Wire.AdminUser; groups: string[] }) =>
    admin.changeAdminGroups(edit.user.username, admin.membershipChange(edit.user.groups, edit.groups)),
    onSuccess: () => { setEditing(null); void refresh(); } });
  const [toggling, setToggling] = useState<{ user: Wire.AdminUser; reason: string } | null>(null);
  const toggle = useMutation({ mutationFn: (edit: { user: Wire.AdminUser; reason: string }) =>
    admin.setAdminUserEnabled(edit.user.username, { enabled: !edit.user.enabled, reason: edit.reason }),
    onSuccess: () => { setToggling(null); void refresh(); } });
  const groups = directory.data?.groups ?? [];
  const options = groups.map(item => ({ value: item.name, label: item.name, description: item.kind === "spoke" ? "Spoke" : "Persona" }));
  return <SpaceBetween size="l">
    <ErrorMessage error={directory.error ?? create.error ?? change.error ?? toggle.error} retry={() => void directory.refetch()} />
    {directory.data && !directory.data.complete && <Alert type="warning">This list is incomplete: the pool has more groups or users than one read returns.</Alert>}
    {create.data && <Alert type="success">Invitation {create.data.invitation} to {create.data.user.username}.</Alert>}
    {toggle.data && <Alert type="info" header={`Owner step: ${toggle.data.enabled ? "enable" : "disable"} sign-in for ${toggle.data.user.username}`}>
      <SpaceBetween size="xs">
        <Box>The shared AIGP pool is add-only for the Console, so nothing is changed yet. The owner runs this command{toggle.data.enabled ? "" : " (the second line ends the sessions already issued)"}:</Box>
        <pre className="reference">{toggle.data.commands.join("\n")}</pre>
        <CopyToClipboard textToCopy={toggle.data.commands.join("\n")} copyButtonText="Copy command" copySuccessText="Command copied" copyErrorText="Copy failed" />
      </SpaceBetween>
    </Alert>}
    {change.data && <Alert type="success">Groups changed for {change.data.user.username}. Their sessions are signed out.</Alert>}
    <Table header={<Header variant="h2" description="Users in the Console's persona and spoke groups of the existing AIGP pool.">Users</Header>}
      items={directory.data?.users ?? []} loading={directory.isLoading} trackBy="username" empty={<Empty>No Console users yet.</Empty>}
      columnDefinitions={[
        { id: "user", header: "User", cell: item => item.username },
        { id: "status", header: "Status", cell: item => item.status === "FORCE_CHANGE_PASSWORD" ? "Invitation pending" : <Status value={item.status.toLowerCase()} /> },
        { id: "sign-in", header: "Sign-in", cell: item => item.enabled ? "Enabled" : "Disabled" },
        { id: "groups", header: "Personas and spokes", cell: item => editing?.user.username === item.username
          ? <Multiselect selectedOptions={options.filter(option => editing.groups.includes(option.value))} options={options}
              onChange={({ detail }) => setEditing({ user: item, groups: detail.selectedOptions.map(option => option.value!) })} />
          : item.groups.join(", ") },
        { id: "actions", header: "Actions", cell: item => !canManage ? null : toggling?.user.username === item.username
          ? <SpaceBetween direction="horizontal" size="xs">
              <Input ariaLabel={`Reason to ${item.enabled ? "disable" : "enable"} ${item.username}`} placeholder="Reason (audited)" value={toggling.reason}
                onChange={({ detail }) => setToggling({ user: item, reason: detail.value })} />
              <Button disabled={!toggling.reason.trim()} loading={toggle.isPending} onClick={() => toggle.mutate({ user: item, reason: toggling.reason.trim() })}>
                {item.enabled ? "Get disable command" : "Get enable command"}</Button>
              <Button variant="link" onClick={() => setToggling(null)}>Cancel</Button></SpaceBetween>
          : editing?.user.username === item.username
          ? <SpaceBetween direction="horizontal" size="xs"><Button loading={change.isPending} onClick={() => change.mutate(editing)}>Save groups</Button>
              <Button variant="link" onClick={() => setEditing(null)}>Cancel</Button></SpaceBetween>
          : <SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setEditing({ user: item, groups: [...item.groups] })}>Change groups</Button>
              {item.groups.some(group => group.startsWith("console-")) &&
                <Button onClick={() => { setToggling({ user: item, reason: "" }); toggle.reset(); }}>{item.enabled ? "Disable" : "Enable"}</Button>}
              {item.status === "FORCE_CHANGE_PASSWORD" && item.groups[0] &&
                <Button variant="link" onClick={() => create.mutate({ email: item.username, group: item.groups[0] })}>Resend invitation</Button>}</SpaceBetween> },
      ]} />
    {canManage && <Container header={<Header variant="h2" description="Cognito sends the invitation. The user sets a password at first sign-in.">Add a user</Header>}>
      <SpaceBetween size="m" direction="horizontal">
        <FormField label="Email"><Input value={email} type="email" onChange={({ detail }) => setEmail(detail.value)} /></FormField>
        <FormField label="First persona or spoke"><Select selectedOption={options.find(option => option.value === group) ?? null} options={options}
          placeholder="Choose a group" onChange={({ detail }) => setGroup(detail.selectedOption.value ?? "")} /></FormField>
        <Box padding={{ top: "l" }}><Button variant="primary" disabled={!email || !group} loading={create.isPending}
          onClick={() => create.mutate({ email, group })}>Send invitation</Button></Box>
      </SpaceBetween>
    </Container>}
  </SpaceBetween>;
}

function Personas() {
  const directory = useQuery({ queryKey: ["admin-users"], queryFn: admin.adminUsers });
  return <SpaceBetween size="m">
    <ErrorMessage error={directory.error} retry={() => void directory.refetch()} />
    <Table header={<Header variant="h2" description={`Assign them on Users. The ${personaLabels.controller} persona creates spoke groups.`}>Personas and spokes</Header>}
      items={directory.data?.groups ?? []} loading={directory.isLoading} trackBy="name" empty={<Empty>No Console groups found.</Empty>}
      columnDefinitions={[
        { id: "name", header: "Group", cell: item => item.name },
        { id: "kind", header: "Kind", cell: item => item.kind === "spoke" ? "Spoke" : "Persona" },
        { id: "actions", header: "Grants", cell: item => item.actions.join(", ") || "None" },
      ]} />
  </SpaceBetween>;
}

function IdentityProviders() {
  const providers = useQuery({ queryKey: ["admin-identity"], queryFn: admin.identityProviders });
  return <SpaceBetween size="m">
    <ErrorMessage error={providers.error} retry={() => void providers.refetch()} />
    <Table header={<Header variant="h2" description="Sign-in uses the existing AIGP Cognito pool.">Identity providers</Header>}
      items={providers.data ?? []} loading={providers.isLoading} trackBy="kind"
      columnDefinitions={[
        { id: "label", header: "Provider", cell: item => item.label },
        { id: "status", header: "Status", cell: item => item.status === "implemented" ? "In use" : "To be implemented" },
        { id: "pool", header: "Pool", cell: item => item.pool_id ? `${item.pool_id} (${item.region})` : "" },
      ]} />
  </SpaceBetween>;
}

function Settings() {
  const canManage = usePermission("settings:manage"), queryClient = useQueryClient();
  const view = useQuery({ queryKey: ["admin-settings"], queryFn: admin.adminSettings });
  const [draft, setDraft] = useState<Wire.ConsoleSettings | null>(null);
  const save = useMutation({ mutationFn: admin.saveAdminSettings, onSuccess: result => {
    queryClient.setQueryData(["admin-settings"], result); setDraft(null); } });
  const current = draft ?? view.data?.settings ?? { retention: { archive_unused_after_days: 30, keep_evidence_days: 365 },
    branding: { console_title: "AIGP Console", accent_colour: "#0972d3" } };
  const edit = (next: Partial<Wire.ConsoleSettings>) => setDraft({ ...current, ...next });
  const number = (value: string) => Number.parseInt(value, 10) || 0;
  return <SpaceBetween size="l">
    <ErrorMessage error={view.error ?? save.error} retry={() => void view.refetch()} />
    {save.isSuccess && <Alert type="success">Settings saved as version {save.data.version}.</Alert>}
    <Container header={<Header variant="h2" description="Saved to Parameter Store with a version and an audit record."
      actions={canManage && <Button variant="primary" disabled={!draft || !view.data} loading={save.isPending}
        onClick={() => view.data && save.mutate({ settings: current, expected_version: view.data.version })}>Save settings</Button>}>Console settings</Header>}>
      <SpaceBetween size="m" direction="horizontal">
        <FormField label="Archive unused entries after (days)"><Input type="number" readOnly={!canManage} value={String(current.retention.archive_unused_after_days)}
          onChange={({ detail }) => edit({ retention: { ...current.retention, archive_unused_after_days: number(detail.value) } })} /></FormField>
        <FormField label="Keep evidence for (days)"><Input type="number" readOnly={!canManage} value={String(current.retention.keep_evidence_days)}
          onChange={({ detail }) => edit({ retention: { ...current.retention, keep_evidence_days: number(detail.value) } })} /></FormField>
        <FormField label="Console title"><Input readOnly={!canManage} value={current.branding.console_title}
          onChange={({ detail }) => edit({ branding: { ...current.branding, console_title: detail.value } })} /></FormField>
        <FormField label="Accent colour"><Input readOnly={!canManage} value={current.branding.accent_colour}
          onChange={({ detail }) => edit({ branding: { ...current.branding, accent_colour: detail.value } })} /></FormField>
      </SpaceBetween>
    </Container>
    <Table header={<Header variant="h2" description="Who saved each version.">Settings history</Header>} items={[...(view.data?.history ?? [])]} trackBy="version"
      empty={<Empty>No settings saved yet.</Empty>} columnDefinitions={[
        { id: "version", header: "Version", cell: item => item.version },
        { id: "actor", header: "Saved by", cell: item => item.actor_ref },
        { id: "at", header: "Saved at", cell: item => new Date(item.saved_at).toLocaleString() },
      ]} />
    <Table header={<Header variant="h2" description="Read only here: production/hardening.toml is the one source.">Hardening profile: {view.data?.profile_name ?? ""}</Header>}
      items={Object.entries(view.data?.profile ?? {}).map(([name, value]) => ({ name, value: JSON.stringify(value) }))} trackBy="name"
      empty={<Empty>The profile file is not part of this deployment.</Empty>} columnDefinitions={[
        { id: "name", header: "Value", cell: item => item.name }, { id: "value", header: "Setting", cell: item => item.value }]} />
    <Retention />
  </SpaceBetween>;
}

// The Owner screen for one admin view.
export function AdminWorkspace({ view }: { view: AdminView }) {
  return view === "users" ? <Users /> : view === "personas" ? <Personas /> : view === "identity" ? <IdentityProviders /> : <Settings />;
}
