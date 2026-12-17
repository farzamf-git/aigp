import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Badge, Box, Button, Checkbox, Container, ExpandableSection, FormField, Header, Input,
  Select, SpaceBetween, Spinner, StatusIndicator, Table, Tabs, Textarea,
} from "@cloudscape-design/components";
import * as api from "./api";
import { ErrorMessage, Ref, usePermission } from "./ui";
import { useSession } from "./session";
import { useAssistantReview } from "./AssistantReview";
import {
  configurationDraft, configurationError, configurationFieldGroups, configurationValueText, type ConfigurationField, type IdentityConfiguration,
} from "./controlConfigurationModel";

const normalizeCapability = (value: string) => value === "rate-limits" ? "gateway" : value.replaceAll("_", "-");
function TabContents({ text }: { text: string }) {
  return <ExpandableSection headerText={<span className="tab-contents-help"><span aria-hidden="true">?</span> What this tab contains</span>}><Box color="text-body-secondary">{text}</Box></ExpandableSection>;
}
export function IdentityDirectory({ identity }: { identity: IdentityConfiguration }) {
  const [groupRef, setGroupRef] = useState("");
  const group = identity.groups.find(item => item.group_ref === groupRef);
  return <SpaceBetween size="m">
    <dl className="control-binding-details identity-provider-details">
      <div><dt>Configured identity provider</dt><dd>{identity.provider_kind || "No provider is configured"}</dd></div>
      <div><dt>Issuer</dt><dd>{identity.issuer ? <Ref value={identity.issuer} /> : "No issuer is configured"}</dd></div>
      <div><dt>OAuth clients</dt><dd>{identity.client_ids.length ? identity.client_ids.map(ref => <div key={ref}><Ref value={ref} /></div>) : "No clients are configured"}</dd></div>
      <div><dt>Required OAuth scope</dt><dd>{identity.required_oauth_scope || "No additional OAuth scope is configured"}</dd></div>
      <div><dt>Directory access</dt><dd><StatusIndicator type={identity.directory_status === "available" ? "success" : "warning"}>{identity.directory_status === "available" ? "Scoped directory read available" : identity.directory_status === "unavailable" ? "Directory could not be read" : "No directory adapter is configured"}</StatusIndicator></dd></div>
      <div><dt>Application scope claim</dt><dd>{identity.scope_claim}</dd></div>
      <div><dt>Security domain</dt><dd>{identity.security_domain_ref || "No security domain is configured"}</dd></div>
      <div><dt>Configuration source</dt><dd>{identity.source}</dd></div>
    </dl>
    <ExpandableSection headerText="Provider, pool and client configuration"><SpaceBetween size="m">
      <div><strong>Identity providers</strong><pre className="bundle-code">{JSON.stringify(identity.identity_providers, null, 2)}</pre></div>
      <div><strong>Pool settings</strong><pre className="bundle-code">{JSON.stringify(identity.pool_configuration, null, 2)}</pre></div>
      <div><strong>OAuth client settings</strong><pre className="bundle-code">{JSON.stringify(identity.client_configurations, null, 2)}</pre></div>
      <div>Directory observed {identity.observed_at ? new Date(identity.observed_at).toLocaleString() : "No directory observation available"}. Identity administration remains with the external identity administrator.</div>
    </SpaceBetween></ExpandableSection>
    {!!identity.directory_reason && <Alert type="info">{identity.directory_reason}</Alert>}
    <Table header={<Header variant="h3" description="Select a group to inspect its scoped access and directory members.">Groups and access</Header>}
      items={identity.groups} selectionType="single" selectedItems={group ? [group] : []} onSelectionChange={({ detail }) => setGroupRef(detail.selectedItems[0]?.group_ref ?? "")}
      ariaLabels={{ selectionGroupLabel: "Select identity group", itemSelectionLabel: (_, item) => `Select group ${item.group_ref}` }}
      columnDefinitions={[
        { id: "group", header: "Group", cell: item => <Ref value={item.group_ref} /> },
        { id: "scopes", header: "Application scopes", cell: item => item.scope_refs.join(", ") || "No application scopes granted" },
        { id: "actions", header: "Allowed actions", cell: item => <ExpandableSection headerText={`${item.actions.length} action grants`}>{item.actions.length ? item.actions.map(action => <div key={action}><Ref value={action} /></div>) : "No actions granted"}</ExpandableSection> },
        { id: "users", header: "Directory members", cell: item => identity.directory_status === "available" ? `${item.users.length}${item.membership_complete ? "" : " · incomplete read"}` : "Directory read unavailable" },
      ]} empty={<Box>No configured access groups are visible in this application.</Box>} />
    {group && <Container header={<Header variant="h3">{group.group_ref} members</Header>}>
      {identity.directory_status === "available" ? <Table items={group.users} columnDefinitions={[
        { id: "user", header: "User", cell: item => <Ref value={item.user_ref} /> },
        { id: "enabled", header: "Access", cell: item => <StatusIndicator type={item.enabled ? "success" : "stopped"}>{item.enabled ? "Enabled" : "Disabled"}</StatusIndicator> },
        { id: "state", header: "Account status", cell: item => item.status },
      ]} empty={<Box>{group.membership_complete ? "No directory members returned for this configured group." : "Directory membership is incomplete; missing users cannot be treated as absent."}</Box>} /> : <Box>Group membership cannot be displayed until the directory read succeeds.</Box>}
    </Container>}
  </SpaceBetween>;
}
function SchemaField({ field, value, disabled, onChange }: { field: ConfigurationField; value: unknown; disabled: boolean; onChange: (value: unknown) => void }) {
  const [raw, setRaw] = useState<string>(), [error, setError] = useState("");
  useEffect(() => { setRaw(undefined); setError(""); }, [field.name, value]);
  const description = `${field.description || `SDK ${field.name} parameter.`}${field.required ? " Required." : " Optional."}`;
  if (field.enum_values.length) return <FormField label={field.label} description={description}><Select ariaLabel={field.label} disabled={disabled} selectedOption={value == null ? null : { value: String(value), label: String(value) }} options={field.enum_values.map(item => ({ value: item, label: item }))} onChange={({ detail }) => onChange(detail.selectedOption.value)} /></FormField>;
  if (field.type === "boolean") return <FormField description={description}><Checkbox checked={value === true} disabled={disabled} onChange={({ detail }) => onChange(detail.checked)}>{field.label}</Checkbox></FormField>;
  if (["string", "integer", "number"].includes(field.type)) return <FormField label={field.label} description={description} errorText={error}><Input ariaLabel={field.label} disabled={disabled} value={raw ?? (value == null ? "" : String(value))} type={field.type === "string" ? "text" : "number"} onChange={({ detail }) => {
    if (field.type === "string") { onChange(detail.value); return; }
    setRaw(detail.value);
    if (!detail.value) { setError(field.required ? `${field.label} is required.` : ""); onChange(undefined); return; }
    const number = Number(detail.value), valid = Number.isFinite(number) && (field.type !== "integer" || Number.isInteger(number));
    setError(valid ? "" : `Enter ${field.type === "integer" ? "an integer" : "a number"}.`);
    onChange(valid ? number : detail.value);
  }} /></FormField>;
  return <FormField label={field.label} description={description} errorText={error} constraintText={`JSON ${field.type}; nested structure is checked against the SDK schema when applied.`}><Textarea ariaLabel={field.label} disabled={disabled} value={raw ?? JSON.stringify(value ?? (field.type === "array" ? [] : {}), null, 2)} rows={4} onChange={({ detail }) => {
    setRaw(detail.value);
    try { const next = JSON.parse(detail.value); setError(""); onChange(next); } catch { setError("Use valid JSON for this parameter."); onChange(detail.value); }
  }} /></FormField>;
}
export function ControlConfigurationWorkspace({ applicationRef, capability, configure = false, onSelectCapability }: { applicationRef: string; capability: string; configure?: boolean; onSelectCapability?: (capability: string) => void }) {
  const queryClient = useQueryClient(), session = useSession(), canManage = usePermission("governance:manage");
  const assistant = useAssistantReview();
  const query = useQuery({ queryKey: ["control-configurations", applicationRef], queryFn: () => api.controlConfigurations(applicationRef), enabled: Boolean(applicationRef) });
  const [selected, setSelected] = useState(capability), [tab, setTab] = useState("parameters"), [notice, setNotice] = useState("");
  const [drafts, setDrafts] = useState<Record<string, { text: string; version: number; governance: string }>>({});
  const origin = useRef(applicationRef); origin.current = applicationRef;
  const scopeEpoch = useRef(0);
  useEffect(() => { scopeEpoch.current += 1; return () => { scopeEpoch.current += 1; }; }, [applicationRef]);
  useEffect(() => { setSelected(capability); }, [capability]);
  useEffect(() => { setDrafts({}); setNotice(""); }, [applicationRef]);
  const entry = query.data?.entries.find(item => normalizeCapability(item.capability) === normalizeCapability(selected)) ?? query.data?.entries[0];
  const draft = entry ? drafts[entry.capability] : undefined, text = draft?.text ?? JSON.stringify(entry ? configurationDraft(entry) : {}, null, 2);
  const error = entry ? configurationError(text, entry) : "";
  const stale = draft && query.data && (draft.version !== entry?.version || draft.governance !== query.data.governance_digest);
  let values: Record<string, unknown> | undefined;
  try { const parsed = JSON.parse(text); if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) values = parsed; } catch { /* preserve raw editor */ }
  const action = useMutation({
    mutationFn: async (request: { applicationRef: string; capability: string; body: Parameters<typeof api.saveControlConfiguration>[2]; isCurrent: () => boolean }) => {
      if (!request.isCurrent()) throw new Error("Your session changed. Reload this configuration before applying.");
      return api.saveControlConfiguration(request.applicationRef, request.capability, request.body);
    },
    onSuccess: async (_, request) => {
      if (!request.isCurrent() || origin.current !== request.applicationRef) return;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["control-configurations", request.applicationRef] }),
        queryClient.invalidateQueries({ queryKey: ["enterprise-governance", request.applicationRef] }),
        queryClient.invalidateQueries({ queryKey: ["build-setup", request.applicationRef] }),
      ]);
      if (!request.isCurrent() || origin.current !== request.applicationRef) return;
      setDrafts(previous => { const next = { ...previous }; delete next[request.capability]; return next; });
      setNotice("Configuration recorded for certification. Existing provider resources are not changed; fresh CI and guarded deployment must bind this configuration.");
    },
    onError: async (_, request) => { if (request.isCurrent() && origin.current === request.applicationRef) await queryClient.invalidateQueries({ queryKey: ["control-configurations", request.applicationRef] }); },
  });
  function edit(value: string) {
    if (!entry || !query.data) return;
    setDrafts(previous => ({ ...previous, [entry.capability]: { text: value, version: previous[entry.capability]?.version ?? entry.version, governance: previous[entry.capability]?.governance ?? query.data!.governance_digest } }));
    setNotice(""); action.reset();
  }
  const disabled = !configure || !canManage || action.isPending;
  function apply() {
    if (disabled || !entry || !query.data || !entry.fields.length || error || stale) return;
    const epoch = scopeEpoch.current;
    action.mutate({ applicationRef, capability: entry.capability, isCurrent: () => session.isCurrentSession() && scopeEpoch.current === epoch,
      body: { expected_version: draft?.version ?? entry.version, expected_governance_digest: draft?.governance ?? query.data.governance_digest, configuration: JSON.parse(text) } });
  }
  return <Container header={<Header variant="h2" description="Inspect the actual SDK configuration, identity directory and inherited gateway. Configuration changes become governed deployment intent.">Blueprint configuration</Header>}>
    <SpaceBetween size="m">
      <ErrorMessage error={query.error ?? action.error} retry={query.error ? () => void query.refetch() : undefined} />
      {query.isLoading && <Spinner />}
      {!!notice && <Alert type="success">{notice}</Alert>}
      {entry && query.data && <>
        {assistant.proposal?.section === "control" && assistant.proposal.control_capability && <Alert type="info" header="Review blueprint configuration proposal" action={<Button disabled={disabled || !configure} onClick={() => {
          const proposal = assistant.proposal!;
          if (proposal.application_ref !== applicationRef || proposal.control_capability !== entry.capability || proposal.governance_digest !== query.data!.governance_digest) {
            setNotice("This proposal belongs to a different blueprint, application or enterprise baseline. Ask the helper for a fresh proposal."); return;
          }
          const proposed = JSON.stringify({ ...configurationDraft(entry), ...proposal.proposed_configuration }, null, 2), invalid = configurationError(proposed, entry);
          if (invalid) { setNotice(`Review the proposed SDK parameters: ${invalid}`); return; }
          edit(proposed); setTab("parameters"); assistant.clear();
        }}>Review in local draft</Button>}>The helper proposed SDK inputs for {assistant.proposal.control_capability}. Review them in editable JSON, then apply through this blueprint's guarded configuration action. No resource has changed.</Alert>}
        <FormField label="Control blueprint"><Select ariaLabel="Control blueprint" disabled={action.isPending} selectedOption={{ value: entry.capability, label: entry.label }} options={query.data.entries.map(item => ({ value: item.capability, label: item.label, description: `${item.required ? "Required platform spine · " : ""}${item.schema_name}` }))} onChange={({ detail }) => { setSelected(detail.selectedOption.value!); onSelectCapability?.(detail.selectedOption.value!); action.reset(); setNotice(""); }} /></FormField>
        <div className="blueprint-config-status"><strong>{entry.label}</strong><Badge color={entry.status === "configured" ? "green" : "grey"}>{entry.status === "configured" ? "Configuration recorded" : entry.status === "binding-only" ? "Profile binding only" : "Not configured"}</Badge>{entry.required && <Badge color="blue">Required spine</Badge>}<Badge color="grey">Inherited by Build</Badge></div>
        {entry.capability === "identity" && <IdentityDirectory identity={query.data.identity} />}
        <Tabs activeTabId={tab} i18nStrings={{ scrollLeftAriaLabel: "Show previous blueprint configuration tabs", scrollRightAriaLabel: "Show next blueprint configuration tabs" }} onChange={({ detail }) => setTab(detail.activeTabId)} tabs={[
          { id: "parameters", label: configure ? "Configure parameters" : "Current parameters", content: <SpaceBetween size="m">
            <TabContents text={`Every ${entry.schema_name} input, its current recorded value, required status and SDK description. ${configure ? "Visual changes generate editable JSON beside the fields. Apply records governed intent and requires fresh certification." : "Missing parameters are explicitly marked not configured; a profile binding alone does not supply a parameter value."}`} />
            {stale && <Alert type="warning" action={<Button onClick={() => setDrafts(previous => { const next = { ...previous }; delete next[entry.capability]; return next; })}>Reload configuration</Button>}>The configuration or enterprise baseline changed while you edited. Reload before applying.</Alert>}
            {configure ? <div className="blueprint-configuration-studio">
              <div className="blueprint-configuration-groups">{entry.fields.length ? configurationFieldGroups(entry.fields).map(group => <ExpandableSection key={`${entry.capability}:${group.label}`} headerText={`${group.label} (${group.fields.length})`} defaultExpanded={group.label === "Core setup"}><div className="blueprint-configuration-fields">{group.fields.map(field => <SchemaField key={field.name} field={field} value={values?.[field.name]} disabled={disabled || !values} onChange={value => {
                if (!values) return; const next = { ...values }; if (value === undefined) delete next[field.name]; else next[field.name] = value; edit(JSON.stringify(next, null, 2));
              }} />)}</div></ExpandableSection>) : <Box>This blueprint has no SDK parameter schema in the registered adapter. Inspect its binding and integration source below.</Box>}</div>
              <aside className="blueprint-configuration-json"><FormField label={`${entry.label} SDK configuration`} errorText={error}><Textarea ariaLabel={`${entry.label} SDK configuration`} rows={16} value={text} disabled={disabled || !entry.fields.length} onChange={({ detail }) => edit(detail.value)} /></FormField>
                <Button variant="primary" disabled={disabled || !entry.fields.length || !!error || !!stale} loading={action.isPending} onClick={apply}>Apply {entry.label.toLowerCase()} configuration</Button>
                <p>Records SDK parameters for certification. Provider changes require a reviewed deployment through the registered adopter.</p>
              </aside>
            </div> : <Table items={entry.fields} columnDefinitions={[
              { id: "parameter", header: "Parameter", cell: field => <><strong>{field.label}</strong><div>{field.name}</div></> },
              { id: "value", header: "Recorded value", cell: field => <pre className="control-parameter-value">{configurationValueText(entry.configuration?.[field.name])}</pre> },
              { id: "required", header: "Requirement", cell: field => field.required ? "Required" : "Optional" },
              { id: "meaning", header: "Purpose", cell: field => field.description || `SDK ${field.name} parameter` },
            ]} empty={<Box>No parameter schema is registered for this integration. Binding and source remain inspectable.</Box>} />}
          </SpaceBetween> },
          { id: "schema", label: "SDK schema", content: <SpaceBetween size="m"><TabContents text={`The complete ${entry.schema_name} JSON schema from ${entry.source_path}, including nested input types, enums, defaults and validation constraints. This describes required SDK inputs; it does not assert a configured provider.`} /><div>SDK type <Ref value={entry.schema_name} /></div><div>Implementation source <Ref value={entry.source_path} /></div><pre className="bundle-code">{JSON.stringify(entry.configuration_schema, null, 2)}</pre></SpaceBetween> },
          { id: "lineage", label: "Binding and lineage", content: <SpaceBetween size="m"><TabContents text="The current application scope, profile references, immutable enterprise baseline digest, configuration version and digest, and adoption state. Changes to recorded configuration require fresh source-bound CI certification." /><dl className="control-binding-details">
            <div><dt>Application</dt><dd><Ref value={applicationRef} /></dd></div><div><dt>Configuration version</dt><dd>{entry.version}</dd></div>
            <div><dt>Bound profiles</dt><dd>{entry.profile_refs.length ? entry.profile_refs.map(ref => <div key={ref}><Ref value={ref} /></div>) : "No profile references bound"}</dd></div>
            <div><dt>Configuration digest</dt><dd>{entry.digest ? <Ref value={entry.digest} /> : "No configuration recorded"}</dd></div>
            <div><dt>Enterprise baseline</dt><dd><Ref value={query.data.governance_digest} /></dd></div><div><dt>Adoption state</dt><dd>{entry.apply_status === "recorded-for-certification" ? "Recorded for certification; provider application is not asserted" : "No configuration applied"}</dd></div>
          </dl></SpaceBetween> },
        ]} />
      </>}
    </SpaceBetween>
  </Container>;
}
