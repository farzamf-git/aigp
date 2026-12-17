import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import {
  Alert, Box, Button, Checkbox, Container, ExpandableSection, FormField, Header, Input,
  Select, SpaceBetween, Spinner, StatusIndicator, Table, Tabs, Textarea,
} from "@cloudscape-design/components";
import * as api from "./api";
import { HarnessLink } from "./PlatformExplorer";
import { Empty, ErrorMessage, JobDetail, Ref, Status, manifestInput, usePermission, useScope } from "./ui";
import {
  agentFields, applyBuildFocusJSON, buildBindingError, buildFocusConfig, capabilityPatch, CONTROL_CAPABILITIES, edgeFields,
  buildSetupError, hasVisualSystemShape, referenceList, setupInput, type BuildAbility, type BuildSetupInput, type BuildSetupView, type ControlCapability,
} from "./controlBuildModel";
import "./ControlBuild.css";
import { useAssistantReview } from "./AssistantReview";
import { useSession } from "./session";
import { buildStarterFiles, editableStarterFiles } from "./buildBundle";
import { EnterpriseTopology } from "./EnterpriseTopology";
import { ControlConfigurationWorkspace } from "./ControlConfigurationWorkspace";

function CapabilityIcon({ capability }: { capability: ControlCapability }) {
  return <svg className="capability-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={capability.path} /></svg>;
}
function LockMark() {
  return <svg aria-hidden="true" className="capability-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round"><rect x="5" y="10" width="14" height="11" rx="2" /><path d="M8 10V6a4 4 0 0 1 8 0v4M12 14v3" /></svg>;
}
function FlowArrow() { return <svg className="flow-arrow" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M3 12h17M14 6l6 6-6 6" /></svg>; }
const capabilityHarnesses: Record<string, { owner: string; label: string; related: string[] }> = {
  identity: { owner: "identity", label: "Identity", related: ["iam", "contracts"] },
  policies: { owner: "policies", label: "Policies", related: ["identity", "config"] },
  contracts: { owner: "contracts", label: "Contracts", related: ["gateway", "orchestration"] },
  guardrails: { owner: "guardrails", label: "Guardrails", related: ["inference", "policies"] },
  context: { owner: "context", label: "Context", related: ["rag", "memory", "cache"] },
  "rate-limits": { owner: "policies", label: "Policies", related: ["gateway", "finops"] },
  finops: { owner: "finops", label: "FinOps", related: ["inference", "observability"] },
  hitl: { owner: "hitl", label: "Human review", related: ["durable", "orchestration"] },
  observability: { owner: "observability", label: "Observability", related: ["health", "testing"] },
  health: { owner: "health", label: "Health", related: ["observability", "deployment"] },
  ci: { owner: "ci", label: "CI", related: ["evaluation", "testing", "registry"] },
  cd: { owner: "cd", label: "CD", related: ["deployment", "registry"] },
  deployment: { owner: "deployment", label: "Deployment", related: ["aws", "agentcore_runtime", "cd"] },
};
function HarnessRelations({ capability }: { capability: ControlCapability }) {
  const relation = capabilityHarnesses[capability.id];
  return <div className="harness-relations" role="group" aria-label={`${capability.title} capability relationships`}>
    <HarnessLink harness={relation.owner}>{relation.label} capability</HarnessLink>
    <span>Connects with</span>{relation.related.map(harness => <HarnessLink harness={harness} key={harness}>{harness.replaceAll("_", " ")}</HarnessLink>)}
  </div>;
}
function GovernanceRelationship({ version, profileRef, systemRef }: { version?: number; profileRef?: string | null; systemRef?: string }) {
  return <ol className="governance-relationship" aria-label="Governance and delivery relationships">
    <li data-stage="control"><LockMark /><div><strong>Universal baseline</strong><span>{version === undefined ? "Load the application baseline" : `Version ${version}`}</span><HarnessLink harness="config">Governed configuration</HarnessLink></div></li>
    <li data-stage="build"><FlowArrow /><div><strong>{systemRef ? "Locked agent system" : "Activated Control profile"}</strong><Ref value={systemRef ?? profileRef} /><HarnessLink harness="core">Composition and binding contracts</HarnessLink></div></li>
    <li data-stage="delivery"><FlowArrow /><div><strong>Certify, then hand off</strong><span><HarnessLink harness="ci">CI</HarnessLink><span aria-hidden="true"> · </span><HarnessLink harness="cd">CD</HarnessLink><span aria-hidden="true"> · </span><HarnessLink harness="deployment">Deployment</HarnessLink></span></div></li>
  </ol>;
}
function BoundReferences({ values, empty = "No profile bound" }: { values: string[]; empty?: string }) {
  return values.length ? <ul className="bound-reference-list">{values.map((value, index) => <li key={`${value}:${index}`}><Ref value={value} /></li>)}</ul> : <Box color="text-body-secondary">{empty}</Box>;
}
function Lifecycle({ items, current, label = "Release lifecycle" }: { items: string[]; current?: number; label?: string }) {
  return <ol className="studio-lifecycle" aria-label={label}>{items.map((item, index) => {
    const complete = current !== undefined && index < current;
    return <li key={item} className={index === current ? "current" : complete ? "complete" : ""} aria-current={index === current ? "step" : undefined}><span aria-hidden="true">{complete ? <svg viewBox="0 0 20 20"><path d="m4 10 4 4 8-8" /></svg> : index + 1}</span>{item}</li>;
  })}</ol>;
}
function CodePane({ children, title, subtitle }: { children: ReactNode; title: string; subtitle?: string }) {
  return <aside className="configuration-studio" aria-label={title}><div className="configuration-studio-heading"><span>{title}</span>{subtitle && <span>{subtitle}</span>}</div><div className="configuration-studio-body">{children}</div></aside>;
}
function ReferenceEditor({ capability, value, disabled, onChange }: { capability: ControlCapability; value: unknown; disabled: boolean; onChange: (value: string | string[] | null) => void }) {
  const references = referenceList(value);
  if (!capability.multiple) return <FormField label={`${capability.title} profile reference`} description="A reference to your adopter's versioned profile."><Input ariaLabel={`${capability.title} profile reference`} value={references[0] ?? ""} placeholder="Enter a configured profile reference" disabled={disabled} onChange={({ detail }) => onChange(detail.value || null)} /></FormField>;
  return <SpaceBetween size="m">
    {!references.length && <Box color="text-body-secondary">No {capability.title.toLowerCase()} profiles are bound.</Box>}
    {references.map((reference, index) => <div className="reference-editor-row" key={index}><FormField label={`${capability.title} profile reference ${index + 1}`}><Input ariaLabel={`${capability.title} profile reference ${index + 1}`} value={reference} disabled={disabled} onChange={({ detail }) => onChange(references.map((item, position) => position === index ? detail.value : item))} /></FormField><Button iconName="remove" variant="icon" ariaLabel={`Remove ${capability.title.toLowerCase()} profile reference ${index + 1}`} disabled={disabled} onClick={() => onChange(references.filter((_, position) => position !== index))} /></div>)}
    <Button iconName="add-plus" disabled={disabled} onClick={() => onChange([...references, ""])}>Add {capability.title.toLowerCase()} binding</Button>
  </SpaceBetween>;
}
function CapabilityNavigation({ selected, values, onSelect }: { selected: string; values?: Record<string, unknown>; onSelect: (id: string) => void }) {
  return <nav className="capability-navigation" aria-label="Control capabilities">{[...new Set(CONTROL_CAPABILITIES.map(item => item.group))].map(group => <div className="capability-group" key={group}><div className="capability-group-title">{group}</div>{CONTROL_CAPABILITIES.filter(item => item.group === group).map(item => {
    const count = referenceList(values?.[item.field]).length;
    return <button className={`capability-choice ${item.id === selected ? "selected" : ""}`} type="button" key={item.id} aria-label={`${item.title} ${count ? `${count} bound references` : "No bound references"}`} aria-pressed={item.id === selected} onClick={() => onSelect(item.id)}><CapabilityIcon capability={item} /><span>{item.title}</span>{" "}<span className={`binding-indicator ${count ? "bound" : ""}`}>{count || "—"}</span></button>;
  })}</div>)}</nav>;
}

export function ControlPlane() {
  const [searchParams] = useSearchParams();
  const assistant = useAssistantReview();
  const { applicationRef } = useScope(), queryClient = useQueryClient();
  const profiles = useQuery({ queryKey: ["control-profiles", applicationRef], queryFn: () => api.controlProfiles(applicationRef), enabled: Boolean(applicationRef) });
  const governance = useQuery({ queryKey: ["enterprise-governance", applicationRef], queryFn: () => api.enterpriseGovernance(applicationRef), enabled: Boolean(applicationRef) });
  const profile = profiles.data?.slice().sort((a, b) => b.version - a.version)[0];
  const canDraft = usePermission("control:draft"), canActivate = usePermission("control:activate"), canSimulate = usePermission("control:simulate"), canGovern = usePermission("governance:manage");
  const [mode, setMode] = useState("enterprise"), [selected, setSelected] = useState("identity"), [configurationCapability, setConfigurationCapability] = useState(searchParams.get("capability") ?? "identity");
  const [profileDocument, setProfileDocument] = useState<string>(), [enterpriseDocument, setEnterpriseDocument] = useState<string>();
  const [enterpriseEditVersion, setEnterpriseEditVersion] = useState<number>(), [enterpriseEditDigest, setEnterpriseEditDigest] = useState<string>();
  const [capabilityDocument, setCapabilityDocument] = useState<string>(), [capabilityError, setCapabilityError] = useState("");
  const [draft, setDraft] = useState<api.ControlDraft>(), [simulation, setSimulation] = useState<api.ControlSimulation>(), [notice, setNotice] = useState("");
  const [fullManifest, setFullManifest] = useState(false), [profileBindingsOpen, setProfileBindingsOpen] = useState(false);
  const [controlView, setControlView] = useState(searchParams.get("view") === "configure" ? "configure" : "overview");
  const capability = CONTROL_CAPABILITIES.find(item => item.id === selected)!;
  const enterprise = mode === "enterprise", canEdit = enterprise ? canGovern : canDraft;
  useEffect(() => {
    assistant.setControlContext({ mode: profileBindingsOpen ? enterprise ? "enterprise" : "application" : "enterprise", governanceDigest: governance.data?.digest ?? null, capability: profileBindingsOpen ? null : configurationCapability === "rate-limits" ? "gateway" : configurationCapability });
    return () => assistant.setControlContext(null);
  }, [profileBindingsOpen, enterprise, governance.data?.digest, configurationCapability, assistant.setControlContext]);
  const text = enterprise
    ? enterpriseDocument ?? (governance.data ? JSON.stringify(governance.data.controls, null, 2) : "")
    : profileDocument ?? (profile ? JSON.stringify({ ...profile, version: profile.version + 1 }, null, 2) : "");
  const input = manifestInput(text, enterprise ? {} : { scope_ref: applicationRef, profile_id: profile?.profile_id ?? "" });
  const values = input.value as Record<string, unknown> | undefined;
  const selectedJSON = capabilityDocument ?? JSON.stringify({ [capability.field]: values?.[capability.field] ?? (capability.multiple ? [] : null), ...(capability.includesMode ? { mode: values?.mode ?? "enforce" } : {}) }, null, 2);
  const available = enterprise ? Boolean(governance.data) : Boolean(profile);
  const baselineChanged = enterpriseEditVersion !== undefined && governance.data !== undefined && enterpriseEditVersion !== governance.data.version;
  const lifecycleStep = simulation?.outcome === "passed" ? 2 : draft ? 1 : 0;
  useEffect(() => {
    if (searchParams.get("view") === "configure" || assistant.proposal?.section === "control") setControlView("configure");
    const requested = searchParams.get("capability") ?? assistant.proposal?.control_capability;
    if (requested) setConfigurationCapability(requested);
    if (assistant.proposal?.section === "control" && !assistant.proposal.control_capability) { setProfileBindingsOpen(true); setMode(assistant.proposal.control_mode); }
  }, [searchParams, assistant.proposal]);
  function clearChecks() { setDraft(undefined); setSimulation(undefined); setNotice(""); action.reset(); }
  function pinEnterpriseSnapshot() {
    if (!enterprise || !governance.data) return;
    setEnterpriseEditVersion(previous => previous ?? governance.data.version);
    setEnterpriseEditDigest(previous => previous ?? governance.data.digest);
    setEnterpriseDocument(previous => previous ?? text);
  }
  function editText(value: string) {
    if (enterprise) { pinEnterpriseSnapshot(); setEnterpriseDocument(value); } else setProfileDocument(value);
    setCapabilityDocument(undefined); setCapabilityError(""); clearChecks();
  }
  function editCapability(value: string | string[] | null) {
    if (!values) return;
    editText(JSON.stringify({ ...values, [capability.field]: value }, null, 2));
  }
  function selectCapability(id: string) {
    if (capabilityError) { setFullManifest(true); return; }
    setSelected(id); setConfigurationCapability(id); setCapabilityDocument(undefined);
  }
  useEffect(() => {
    setProfileDocument(undefined); setEnterpriseDocument(undefined); setDraft(undefined); setSimulation(undefined);
    setCapabilityDocument(undefined); setCapabilityError(""); setNotice(""); setEnterpriseEditVersion(undefined); setEnterpriseEditDigest(undefined);
  }, [applicationRef]);
  const action = useMutation({ mutationFn: async (operation: string) => {
    setNotice("");
    if (operation === "governance") {
      if (input.error || capabilityError || !governance.data) throw new Error(input.error || capabilityError || "Load the enterprise baseline before saving.");
      if (baselineChanged) throw new Error("Universal controls changed while you edited. Reload the baseline and reapply your changes.");
      await api.saveEnterpriseGovernance({ application_ref: applicationRef, expected_version: enterpriseEditVersion ?? governance.data.version, controls: input.value });
      await queryClient.invalidateQueries({ queryKey: ["enterprise-governance", applicationRef] });
      setEnterpriseDocument(undefined); setEnterpriseEditVersion(undefined); setEnterpriseEditDigest(undefined); setCapabilityDocument(undefined); setCapabilityError("");
      setNotice("Universal controls saved. Application profiles must preserve these bindings before Build can certify a candidate.");
    } else if (operation === "draft") {
      if (input.error || capabilityError) throw new Error(input.error || capabilityError);
      setDraft(await api.createControlDraft(input.value)); setSimulation(undefined); setNotice("Draft saved. Resolve and simulate before activating.");
    } else if (operation === "resolve") { setDraft(await api.resolveControlDraft(draft!.draft_ref)); setNotice("Effective profile resolved."); }
    else if (operation === "simulate") setSimulation(await api.simulateControlDraft(draft!.draft_ref));
    else {
      await api.activateControlDraft(draft!);
      await queryClient.invalidateQueries({ queryKey: ["control-profiles"] });
      await queryClient.invalidateQueries({ queryKey: ["enterprise-governance"] });
      await queryClient.invalidateQueries({ queryKey: ["control-activation"] });
      setDraft(undefined); setSimulation(undefined); setProfileDocument(undefined); setCapabilityDocument(undefined); setCapabilityError(""); setNotice("Control profile activated. Rebind systems to this version before CI.");
    }
  }, onError: async (error, operation) => {
    if (operation === "governance" && error instanceof api.ApiError && error.status === 409) {
      // Preserve the edited snapshot and its original expected version.
      // Fetch the conflict so the user can explicitly reload, never clobber it.
      await queryClient.invalidateQueries({ queryKey: ["enterprise-governance", applicationRef] });
    }
  }});
  return <div className="studio-layout"><SpaceBetween size="l">
    <Header variant="h1" description="Set the baseline. Bind each capability. Build inherits these controls.">Control profiles</Header>
    <ErrorMessage error={profiles.error ?? governance.error ?? action.error} retry={profiles.error || governance.error ? () => { void profiles.refetch(); void governance.refetch(); } : undefined} />
    {!!notice && <Alert type="info">{notice}</Alert>}
    {assistant.proposal?.section === "control" && !assistant.proposal.control_capability && <Container header={<Header variant="h2">Review helper proposal</Header>}><SpaceBetween size="m"><Box>The helper proposes editor input. Review the generated configuration, then apply through the usual guarded Control workflow.</Box><pre className="bundle-code">{JSON.stringify(assistant.proposal.proposed_configuration, null, 2)}</pre><SpaceBetween direction="horizontal" size="s"><Button disabled={!canEdit || action.isPending || Boolean(input.error || capabilityError)} onClick={() => {
      if (assistant.proposal!.application_ref !== applicationRef || assistant.proposal!.control_mode !== mode
        || assistant.proposal!.governance_digest !== (governance.data?.digest ?? null)) {
        setNotice("This helper proposal belongs to a different Control mode or baseline. Request a fresh proposal for the selected controls."); return;
      }
      const proposed = assistant.proposal!.proposed_configuration as Record<string, unknown>;
      const keys = Object.keys(proposed);
      const allowed = CONTROL_CAPABILITIES.map(item => item.field as string).concat("mode");
      if (keys.some(key => !allowed.includes(key))) { setNotice("This helper proposal contains fields outside the universal control capabilities. Review and edit it before applying."); return; }
      const invalid = CONTROL_CAPABILITIES.filter(item => item.field in proposed).map(item => capabilityPatch(JSON.stringify({ [item.field]: proposed[item.field], ...(item.includesMode && "mode" in proposed ? { mode: proposed.mode } : {}) }), item).error).find(Boolean);
      if (invalid || "mode" in proposed && !["enforce", "canary", "log_only"].includes(String(proposed.mode))) { setNotice(invalid || "Choose an allowed control mode."); return; }
      editText(JSON.stringify({ ...values, ...proposed }, null, 2)); setControlView("configure"); assistant.clear();
    }}>Apply proposal to local draft</Button><Button onClick={assistant.clear}>Dismiss proposal</Button></SpaceBetween></SpaceBetween></Container>}
    {enterprise && baselineChanged && <Alert type="warning" action={<Button onClick={() => { setEnterpriseDocument(undefined); setEnterpriseEditVersion(undefined); setEnterpriseEditDigest(undefined); setCapabilityDocument(undefined); setCapabilityError(""); clearChecks(); }}>Reload baseline</Button>}>Universal controls changed while you edited. Reload the baseline to discard these local edits and use the current version.</Alert>}
    <Tabs activeTabId={controlView} i18nStrings={{ scrollLeftAriaLabel: "Show previous control sections", scrollRightAriaLabel: "Show next control sections" }} onChange={({ detail }) => { if (!action.isPending && !capabilityError) setControlView(detail.activeTabId); }} tabs={[
      { id: "overview", label: "Current setup", disabled: action.isPending || !!capabilityError, content: <SpaceBetween size="l">
        <GovernanceRelationship version={governance.data?.version} profileRef={governance.data?.active_control_profile_ref} />
        <Container header={<Header variant="h2" description="Enterprise requirements flow from the hub into every application spoke. Select a capability to inspect its current bindings.">Enterprise controls</Header>}>
          <div className="control-overview-map" aria-label="Enterprise control architecture">
            <div className="control-hub"><LockMark /><strong>Enterprise baseline</strong><span>Version {governance.data?.version ?? "—"}</span><StatusIndicator type={governance.data?.active_control_profile_ref ? "success" : "warning"}>{governance.data?.active_control_profile_ref ? "Active profile" : "Activation required"}</StatusIndicator></div>
            <div className="control-spokes">{[...new Set(CONTROL_CAPABILITIES.map(item => item.group))].map(group => <section key={group} aria-label={group}><h3>{group}</h3>{CONTROL_CAPABILITIES.filter(item => item.group === group).map(item => {
              const count = referenceList(governance.data?.controls[item.field as keyof typeof governance.data.controls]).length;
              return <button type="button" key={item.id} aria-label={`Inspect ${item.title} ${count ? `${count} bound` : "Unbound"} current setup`} aria-pressed={selected === item.id} onClick={() => selectCapability(item.id)}><CapabilityIcon capability={item} /><span>{item.title}</span>{" "}<span className={`binding-indicator ${count ? "bound" : ""}`}>{count ? `${count} bound` : "Unbound"}</span></button>;
            })}</section>)}</div>
          </div>
        </Container>
        <div className="control-spine-row" role="group" aria-label="Enterprise integration spines">{[["gateway", "Gateway", "Ingress, authorized routes, interceptors and tool invocation"], ["registry", "Registry", "Registered capability manifests and versioned discovery"], ["routing", "Routing", "Model and capability route selection"]].map(([id, label, description]) => <button key={id} type="button" aria-pressed={configurationCapability === id} onClick={() => setConfigurationCapability(id)}><strong>{label}</strong><span>Enterprise spine · inherited</span><small>{description}</small></button>)}</div>
        <Button onClick={() => setControlView("configure")}>Configure blueprint parameters</Button>
      </SpaceBetween> },
      { id: "configure", label: "Configure controls", disabled: action.isPending || !!capabilityError, content: null },
    ]} />
    <ControlConfigurationWorkspace applicationRef={applicationRef} capability={configurationCapability} onSelectCapability={setConfigurationCapability} configure={controlView === "configure"} />
    {controlView === "configure" && <ExpandableSection headerText="Profile bindings and activation" expanded={profileBindingsOpen} onChange={({ detail }) => { if (!action.isPending) setProfileBindingsOpen(detail.expanded); }}>
    <SpaceBetween size="l"><Box color="text-body-secondary">Advanced profile workflow: bind versioned references to enterprise or application profiles. SDK parameter configuration above is recorded separately; resolving, simulating and activating a profile controls its binding lifecycle.</Box>
    <GovernanceRelationship version={governance.data?.version} profileRef={governance.data?.active_control_profile_ref} />
    <Tabs activeTabId={mode} i18nStrings={{ scrollLeftAriaLabel: "Show previous control views", scrollRightAriaLabel: "Show next control views" }} onChange={({ detail }) => { if (action.isPending || capabilityError) return; setMode(detail.activeTabId); setCapabilityDocument(undefined); setCapabilityError(""); action.reset(); }} tabs={[
      { id: "enterprise", label: "Enterprise baseline", disabled: action.isPending, content: <Box color="text-body-secondary">Required by every agent system in this application.</Box> },
      { id: "application", label: "Application profile", disabled: action.isPending, content: <Box color="text-body-secondary">Add restrictions, check bindings, then activate a version.</Box> },
    ]} />
    {(enterprise ? governance.isLoading : profiles.isLoading) && <Spinner />}
    {!available && !(enterprise ? governance.isLoading : profiles.isLoading) && !(enterprise ? governance.error : profiles.error) && <Empty>{enterprise ? "No enterprise baseline is configured for this application." : "No Control profile is available for this application."}</Empty>}
    {available && <>
      <div className="control-studio">
        <CapabilityNavigation selected={selected} values={values} onSelect={selectCapability} />
        <div className="capability-workbench">
          <div className="capability-workbench-heading"><CapabilityIcon capability={capability} /><div><h2>{capability.title}</h2><p>{capability.description}</p></div></div>
          <SpaceBetween size="l">
            <div className="binding-flow" role="group" aria-label={`${capability.title} binding flow`}><div><strong>{enterprise ? "Enterprise baseline" : "Application profile"}</strong><small>Governed scope</small></div><FlowArrow /><div className="binding-flow-destination"><CapabilityIcon capability={capability} />{capability.title}<small>{referenceList(values?.[capability.field]).length ? "Profile bound" : "Awaiting a reference"}</small></div><FlowArrow /><div><strong>Adopter port</strong><small>Implements the profile</small></div></div>
            <div className="capability-bindings" role="group" aria-label={`${capability.title} bound profiles`}><BoundReferences values={referenceList(values?.[capability.field])} /></div>
            <ReferenceEditor capability={capability} value={values?.[capability.field]} disabled={!canEdit || action.isPending || Boolean(input.error || capabilityError)} onChange={editCapability} />
            <HarnessRelations capability={capability} />
            <ExpandableSection headerText={`How ${capability.title.toLowerCase()} applies`}><div className="binding-explanation"><p>The profile reference points to your adopter's implementation. Saving a binding does not execute its policies. The universal baseline constrains application profiles; Build inherits the activated profile.</p></div><StatusIndicator type="info">Binding configuration</StatusIndicator></ExpandableSection>
            {selected === "policies" && <FormField label="Control mode"><Select ariaLabel="Control mode" disabled={!canEdit || action.isPending || Boolean(input.error || capabilityError)} selectedOption={{ value: typeof values?.mode === "string" ? values.mode : "enforce", label: values?.mode === "log_only" ? "Log only" : values?.mode === "canary" ? "Canary" : "Enforce" }} options={[{ value: "enforce", label: "Enforce" }, { value: "canary", label: "Canary" }, { value: "log_only", label: "Log only" }]} onChange={({ detail }) => editText(JSON.stringify({ ...values, mode: detail.selectedOption.value }, null, 2))} /></FormField>}
            {enterprise && governance.data && <div className="studio-version"><span>Baseline version {enterpriseEditVersion ?? governance.data.version}</span><ExpandableSection headerText="Baseline digest"><Ref value={enterpriseEditDigest ?? governance.data.digest} /></ExpandableSection></div>}
          </SpaceBetween>
        </div>
        <CodePane title="Configuration" subtitle={enterprise ? "Universal controls" : `Profile version ${profile ? profile.version + 1 : "—"}`}>
          <SpaceBetween size="m">
            <FormField label={`${capability.title} configuration`} errorText={capabilityError}><Textarea ariaLabel={`${capability.title} configuration`} rows={7} value={selectedJSON} disabled={!canEdit || action.isPending || Boolean(input.error)} onChange={({ detail }) => {
              pinEnterpriseSnapshot(); setCapabilityDocument(detail.value); clearChecks();
              const result = capabilityPatch(detail.value, capability);
              setCapabilityError(result.error);
              if (result.patch && values) { const next = JSON.stringify({ ...values, ...result.patch }, null, 2); if (enterprise) setEnterpriseDocument(next); else setProfileDocument(next); }
            }} /></FormField>
            <ExpandableSection headerText="Full manifest" expanded={fullManifest} onChange={({ detail }) => setFullManifest(detail.expanded)}>
              <FormField label={enterprise ? "Universal controls" : "Control manifest"} errorText={input.error}><Textarea ariaLabel={enterprise ? "Universal controls" : "Control manifest"} rows={16} value={text} onChange={({ detail }) => editText(detail.value)} disabled={!canEdit || action.isPending} /></FormField>
            </ExpandableSection>
            {enterprise && <Button variant="primary" disabled={!canGovern || baselineChanged || !!input.error || !!capabilityError || action.isPending} loading={action.isPending && action.variables === "governance"} onClick={() => action.mutate("governance")}>Save universal controls</Button>}
          </SpaceBetween>
        </CodePane>
      </div>
      {!enterprise && <Container header={<Header variant="h2">Profile lifecycle</Header>}>
        <SpaceBetween size="m">
          <Lifecycle items={["Draft", "Resolve", "Check bindings", "Activate"]} current={lifecycleStep} />
          <SpaceBetween direction="horizontal" size="s"><Button variant="primary" disabled={!profile || !canDraft || !!input.error || !!capabilityError || action.isPending} loading={action.isPending && action.variables === "draft"} onClick={() => action.mutate("draft")}>Create draft</Button><Button disabled={!draft || action.isPending} onClick={() => action.mutate("resolve")}>Resolve effective</Button><Button disabled={!draft || !canSimulate || action.isPending} onClick={() => action.mutate("simulate")}>Run simulation</Button><Button disabled={!draft || simulation?.outcome !== "passed" || simulation.effective_digest !== draft.effective_digest || !canActivate || action.isPending} onClick={() => action.mutate("activate")}>Activate</Button></SpaceBetween>
          {draft && <div>Draft <Ref value={draft.draft_ref} /><div>Effective digest <Ref value={draft.effective_digest} /></div></div>}
          {simulation && <><Status value={simulation.outcome} /><Table header={<Header variant="h3">Simulation findings</Header>} items={simulation.findings ?? []} columnDefinitions={[{ id: "capability", header: "Capability", cell: item => item.capability }, { id: "outcome", header: "Outcome", cell: item => <Status value={item.outcome} /> }, { id: "reason", header: "Reason", cell: item => item.reason_code }]} /></>}
        </SpaceBetween>
      </Container>}
    </>}
    </SpaceBetween></ExpandableSection>}
  </SpaceBetween></div>;
}

const abilities: { id: BuildAbility; title: string; description: string }[] = [
  { id: "agents", title: "Agents", description: "Compose the agents and bind their workload requirements." },
  { id: "connections", title: "Connections", description: "Define authorized operations and contracts between nodes." },
  { id: "evaluation", title: "Evaluation", description: "Choose the evaluation profiles required by this system." },
  { id: "runtime", title: "Runtime", description: "Bind the runtime requirements your adopter implements." },
  { id: "boundaries", title: "Boundaries", description: "Define entry points and system output contracts." },
];
function LinesEditor({ label, values, disabled, onChange }: { label: string; values: string[]; disabled: boolean; onChange: (values: string[]) => void }) {
  return <FormField label={label} description="One reference per line."><Textarea ariaLabel={label} value={values.join("\n")} rows={4} disabled={disabled} onChange={({ detail }) => onChange(detail.value ? detail.value.split("\n") : [])} /></FormField>;
}
function ProfileBand({ title, harnesses, children }: { title: string; harnesses: [string, string][]; children: ReactNode }) {
  return <section className="profile-band" aria-label={`${title} bindings`}><div className="profile-band-heading"><h3>{title}</h3>{harnesses.map(([harness, label]) => <HarnessLink harness={harness} key={harness}>{label}</HarnessLink>)}</div><div className="profile-band-fields">{children}</div></section>;
}
const agentProfileGroups: { title: string; harnesses: [string, string][]; fields: (typeof agentFields)[number][0][] }[] = [
  { title: "Interface", harnesses: [["contracts", "Contracts"]], fields: ["input_contract_ref", "output_contract_ref"] },
  { title: "Behavior", harnesses: [["registry", "Registry"], ["prompts", "Prompts"]], fields: ["registry_manifest_ref", "prompt_bundle_ref"] },
  { title: "Knowledge", harnesses: [["context", "Context"], ["memory", "Memory"]], fields: ["context_profile_ref", "memory_profile_ref"] },
  { title: "Authority", harnesses: [["identity", "Identity"], ["policies", "Policies"]], fields: ["identity_requirement_ref"] },
  { title: "Compute", harnesses: [["inference", "Inference"], ["agentcore_runtime", "Runtime"]], fields: ["inference_requirement_ref", "runtime_requirement_ref"] },
];
function AgentProfiles({ agent, disabled, onChange }: { agent: api.AgentBinding; disabled: boolean; onChange: (field: string, value: unknown) => void }) {
  return <div className="agent-profile-composition" role="group" aria-label={`Profile composition for ${agent.agent_ref}`}>
    <div className="selected-workload"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="4" y="6" width="16" height="14" rx="3" /><path d="M12 6V3M9 12h.1M15 12h.1M9 16h6" /></svg><div><strong>Selected agent</strong><Ref value={agent.agent_ref} /></div><HarnessLink harness="orchestration">Composition</HarnessLink></div>
    {agentProfileGroups.map(group => <ProfileBand key={group.title} title={group.title} harnesses={group.harnesses}><div className="ability-fields">{agentFields.filter(([field]) => group.fields.includes(field)).map(([field, label]) => <FormField label={label} key={field}><Input ariaLabel={label} value={agent[field] ?? ""} disabled={disabled} onChange={({ detail }) => onChange(field, field === "memory_profile_ref" && !detail.value ? null : detail.value)} /></FormField>)}</div></ProfileBand>)}
  </div>;
}
function ConnectionProfiles({ edge, agentRefs, disabled, onChange }: { edge: api.SystemEdge; agentRefs: string[]; disabled: boolean; onChange: (field: string, value: unknown) => void }) {
  return <div className="connection-profile-composition">
    {[
      { title: "Route authority", harnesses: [["gateway", "Gateway"], ["policies", "Policies"]] as [string, string][], fields: ["operation", "authorization_action"] },
      { title: "Boundary contracts", harnesses: [["contracts", "Contracts"]] as [string, string][], fields: ["input_contract_ref", "output_contract_ref"] },
      { title: "Iteration and verification", harnesses: [["durable", "Durable"], ["orchestration", "Orchestration"]] as [string, string][], fields: ["termination_condition_ref"] },
    ].map(group => <ProfileBand key={group.title} title={group.title} harnesses={group.harnesses}><div className="ability-fields">
      {edgeFields.filter(([field]) => group.fields.includes(field)).map(([field, label]) => <FormField label={label} key={field}><Input ariaLabel={label} value={edge[field] ?? ""} disabled={disabled} onChange={({ detail }) => onChange(field, field === "termination_condition_ref" && !detail.value ? null : detail.value)} /></FormField>)}
      {group.fields.includes("termination_condition_ref") && <>
        <FormField label="Maximum iterations"><Input ariaLabel="Maximum iterations" type="number" value={edge.max_iterations == null ? "" : String(edge.max_iterations)} disabled={disabled} onChange={({ detail }) => { if (!detail.value) onChange("max_iterations", null); else if (/^\d+$/.test(detail.value)) onChange("max_iterations", Number(detail.value)); }} /></FormField>
        <FormField label="Verifier agent"><Select ariaLabel="Verifier agent" selectedOption={edge.verifier_agent_ref ? { value: edge.verifier_agent_ref, label: edge.verifier_agent_ref } : { value: "", label: "No verifier" }} options={[{ value: "", label: "No verifier" }, ...agentRefs.map(ref => ({ value: ref, label: ref }))]} disabled={disabled} onChange={({ detail }) => onChange("verifier_agent_ref", detail.selectedOption.value || null)} /></FormField>
      </>}
    </div></ProfileBand>)}
  </div>;
}
function AbilityFlow({ nodes }: { nodes: { title: string; detail?: string }[] }) {
  return <div className="ability-flow" role="group" aria-label="Selected capability flow">{nodes.map((node, index) => <div className="ability-flow-step" key={index}>{index > 0 && <FlowArrow />}<div><strong>{node.title}</strong>{node.detail && <Ref value={node.detail} />}</div></div>)}</div>;
}
function DeliverySetupEditor({ view, pending, canEdit, text, error, onChange, onApply, onReload }: {
  view: BuildSetupView; pending: boolean; canEdit: boolean; text: string; error: string;
  onChange: (text: string) => void; onApply: () => void; onReload: () => void;
}) {
  let values = setupInput(view);
  let visualShape = false;
  try {
    const parsed = JSON.parse(text);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
      && ["use_case", "owner_ref", "runtime_ref", "sdk_ref", "orchestration_ref", "identity_ref"].every(field => typeof parsed[field] === "string")
      && ["required_gate_refs", "evaluation_profile_refs"].every(field => Array.isArray(parsed[field]) && parsed[field].every((ref: unknown) => typeof ref === "string"))
      && (parsed.budget_profile_ref === null || typeof parsed.budget_profile_ref === "string")
      && Number.isInteger(parsed.expected_version)) { values = parsed; visualShape = true; }
  } catch { /* Keep invalid text editable without driving controls. */ }
  const disabled = pending || !canEdit || !visualShape;
  const change = (field: keyof BuildSetupInput, value: unknown) => onChange(JSON.stringify({ ...values, [field]: value }, null, 2));
  const choice = (field: "runtime_ref" | "sdk_ref" | "orchestration_ref" | "identity_ref" | "budget_profile_ref", label: string, refs: string[], nullable = false) =>
    <FormField label={label} key={field} description={refs.length ? "Available in this adopter configuration." : "No supported choice is registered. Ask an administrator to configure the adopter."}>
      <Select ariaLabel={label} disabled={disabled || !refs.length} selectedOption={values[field] ? { value: values[field]!, label: values[field]! } : nullable ? { value: "", label: "No workload budget profile" } : null}
        options={[...(nullable ? [{ value: "", label: "No workload budget profile" }] : []), ...refs.map(ref => ({ value: ref, label: ref }))]} onChange={({ detail }) => change(field, detail.selectedOption.value || (nullable ? null : ""))} />
    </FormField>;
  const checks = (field: "required_gate_refs" | "evaluation_profile_refs", title: string, refs: string[], mandatory: string[]) => <section className="setup-checks" aria-label={title}><h3>{title}</h3>
    {!refs.length && <Box color="text-body-secondary">No {title.toLowerCase()} registered by this adopter.</Box>}
    {refs.map(ref => <Checkbox key={ref} checked={Array.isArray(values[field]) && values[field].includes(ref)} disabled={disabled || mandatory.includes(ref)}
      description={mandatory.includes(ref) ? "Inherited requirement · cannot be removed" : "Additional workload requirement"}
      onChange={({ detail }) => change(field, detail.checked ? [...values[field], ref] : values[field].filter(item => item !== ref))}>{ref}</Checkbox>)}
  </section>;
  return <div className="setup-studio"><Container header={<Header variant="h2" description="Bind delivery intent to this use case. Only adopter-supported choices can be applied.">Workload delivery setup</Header>}>
    <SpaceBetween size="l">{view.configuration_status !== "registered" && <Alert type="warning">Delivery choices are not registered for this adopter. Ask an administrator to register the supported runtime, SDK, orchestration and CI requirements before applying a setup.</Alert>}<div className="ability-fields">
      <FormField label="Use case"><Input ariaLabel="Use case" disabled={disabled} value={values.use_case} onChange={({ detail }) => change("use_case", detail.value)} /></FormField>
      <FormField label="Accountable owner"><Input ariaLabel="Accountable owner" disabled={disabled} value={values.owner_ref} onChange={({ detail }) => change("owner_ref", detail.value)} /></FormField>
      {choice("runtime_ref", "Runtime", view.choices.runtime_refs)}
      {choice("sdk_ref", "SDK release", view.choices.sdk_refs)}
      {choice("orchestration_ref", "Orchestration", view.choices.orchestration_refs)}
      {choice("identity_ref", "Workload identity", view.choices.identity_refs)}
      {choice("budget_profile_ref", "Budget profile", view.choices.budget_profile_refs, true)}
    </div><div className="setup-gate-columns">
      {checks("required_gate_refs", "Required CI gates", view.choices.gate_refs, view.mandatory_gate_refs)}
      {checks("evaluation_profile_refs", "Required evaluations", view.choices.evaluation_profile_refs, view.mandatory_evaluation_profile_refs)}
    </div>{[...view.mandatory_gate_refs.filter(ref => !values.required_gate_refs.includes(ref)), ...view.mandatory_evaluation_profile_refs.filter(ref => !values.evaluation_profile_refs.includes(ref))].length > 0 && <Button disabled={disabled} onClick={() => onChange(JSON.stringify({ ...values, required_gate_refs: [...new Set([...values.required_gate_refs, ...view.mandatory_gate_refs])], evaluation_profile_refs: [...new Set([...values.evaluation_profile_refs, ...view.mandatory_evaluation_profile_refs])] }, null, 2))}>Adopt inherited CI requirements</Button>}<Alert type="info">Inherited controls stay locked. CI certification requires evidence for every selected gate and evaluation, tied to the applied setup digest.</Alert></SpaceBetween>
  </Container><CodePane title="Delivery setup" subtitle={`Reviewed version ${values.expected_version}`}>
    <SpaceBetween size="m"><FormField label="Delivery setup configuration" errorText={error}><Textarea ariaLabel="Delivery setup configuration" rows={16} value={text} disabled={pending || !canEdit} onChange={({ detail }) => onChange(detail.value)} /></FormField>
      <SpaceBetween direction="horizontal" size="s"><Button variant="primary" disabled={pending || !canEdit || !!error} loading={pending} onClick={onApply}>Apply delivery setup</Button><Button disabled={pending} onClick={onReload}>Reload setup</Button></SpaceBetween>
      {view.setup && <ExpandableSection headerText="Setup lineage"><div>Updated by <Ref value={view.setup.updated_by_ref} /></div><div>Digest <Ref value={view.setup.digest} /></div></ExpandableSection>}
    </SpaceBetween>
  </CodePane></div>;
}

export function BuildPlane() {
  const [searchParams] = useSearchParams();
  const assistant = useAssistantReview();
  const session = useSession(), mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const { applicationRef } = useScope(), queryClient = useQueryClient();
  const systemQuery = useQuery({ queryKey: ["systems"], queryFn: api.systems });
  const governance = useQuery({ queryKey: ["enterprise-governance", applicationRef], queryFn: () => api.enterpriseGovernance(applicationRef), enabled: Boolean(applicationRef) });
  const candidateQuery = useQuery({ queryKey: ["build-candidates", applicationRef], queryFn: () => api.buildCandidates(applicationRef), refetchInterval: 3000, enabled: Boolean(applicationRef) });
  const targetQuery = useQuery({ queryKey: ["build-targets"], queryFn: api.buildTargets });
  const nominations = useQuery({ queryKey: ["build-nominations", applicationRef], queryFn: () => api.buildNominations(applicationRef), enabled: Boolean(applicationRef) });
  const [selectedSystemRef, setSelectedSystemRef] = useState("");
  const systemOptions = systemQuery.data?.filter(item => item.application_ref === applicationRef) ?? [];
  const system = systemOptions.find(item => item.system_ref === selectedSystemRef) ?? systemOptions[0];
  const setupQuery = useQuery({ queryKey: ["build-setup", applicationRef, system?.system_ref, system], queryFn: () => api.buildSetup(system!.system_ref), enabled: Boolean(system) });
  useEffect(() => {
    assistant.setBuildContext(system && setupQuery.data?.selected_system_digest ? {
      systemRef: system.system_ref, systemDigest: setupQuery.data.selected_system_digest,
      setupDigest: setupQuery.data.setup?.digest ?? null, governanceDigest: governance.data?.digest ?? null,
    } : null);
    return () => assistant.setBuildContext(null);
  }, [system?.system_ref, setupQuery.data?.selected_system_digest, setupQuery.data?.setup?.digest, governance.data?.digest, assistant.setBuildContext]);
  const requestedStage = ["inherited", "setup", "compose", "certify", "bundle", "nominate"].includes(searchParams.get("stage") ?? "") ? searchParams.get("stage")! : "inherited";
  const [stage, setStage] = useState(requestedStage), [setupDocument, setSetupDocument] = useState<string>(), [setupEditVersion, setSetupEditVersion] = useState<number>();
  const stageNavigation = useRef<HTMLElement>(null);
  const [stageScroll, setStageScroll] = useState({ before: false, after: false });
  useLayoutEffect(() => {
    const navigation = stageNavigation.current;
    if (!navigation) return;
    const refresh = () => setStageScroll({
      before: navigation.scrollLeft > 1,
      after: navigation.scrollLeft + navigation.clientWidth < navigation.scrollWidth - 1,
    });
    navigation.querySelector<HTMLElement>('[aria-current="step"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
    refresh();
    const observer = new ResizeObserver(refresh); observer.observe(navigation);
    navigation.addEventListener("scroll", refresh, { passive: true });
    return () => { observer.disconnect(); navigation.removeEventListener("scroll", refresh); };
  }, [stage]);
  const [document, setDocument] = useState<string>(), [notice, setNotice] = useState(""), [jobRef, setJobRef] = useState("");
  const [ability, setAbility] = useState<BuildAbility>("agents"), [selectedAgentRef, setSelectedAgentRef] = useState(""), [selectedEdgeRef, setSelectedEdgeRef] = useState("");
  const [abilityDocument, setAbilityDocument] = useState<string>(), [abilityError, setAbilityError] = useState("");
  const [lockedCapabilityId, setLockedCapabilityId] = useState<string>();
  const [bundleFile, setBundleFile] = useState("app.py"), [starterEdits, setStarterEdits] = useState<Record<string, string>>({});
  const lockedCapability = CONTROL_CAPABILITIES.find(item => item.id === lockedCapabilityId);
  const [validation, setValidation] = useState<Awaited<ReturnType<typeof api.validateSystem>>>(), [candidateRef, setCandidateRef] = useState(""), [targetRef, setTargetRef] = useState("");
  const text = document ?? (system ? JSON.stringify(system, null, 2) : "");
  const input = useMemo(() => manifestInput(text, system ? { application_ref: system.application_ref, system_ref: system.system_ref, environment: system.environment } : {}),
    [text, system?.application_ref, system?.system_ref, system?.environment]);
  const boundaryError = !input.error && system ? buildBindingError(input.value, system) : "";
  const visualShapeError = !input.error && !boundaryError && !hasVisualSystemShape(input.value) ? "Complete the agent, connection, and reference list fields before saving this system." : "";
  const manifestError = input.error || boundaryError || visualShapeError;
  const inputError = manifestError || abilityError;
  const visual = !manifestError && hasVisualSystemShape(input.value) ? input.value : system;
  const dirty = Boolean(abilityError) || document !== undefined && (!!inputError || JSON.stringify(input.value) !== JSON.stringify(system));
  const canEdit = usePermission("build:edit"), canSubmit = usePermission("build:submit-ci"), canTest = usePermission("build:test"), canNominate = usePermission("build:nominate");
  const setupText = setupDocument ?? (setupQuery.data ? JSON.stringify(setupInput(setupQuery.data), null, 2) : "");
  let setupError = "";
  if (setupQuery.data) {
    try { setupError = buildSetupError(JSON.parse(setupText), setupQuery.data, setupEditVersion ?? setupQuery.data.setup?.version ?? 0); }
    catch { setupError = "Invalid JSON. Check quotation marks, commas, and brackets."; }
  }
  const setupDirty = setupDocument !== undefined && (Boolean(setupError) || setupQuery.data && setupDocument !== JSON.stringify(setupInput(setupQuery.data), null, 2));
  const setupChanged = setupEditVersion !== undefined && setupEditVersion !== (setupQuery.data?.setup?.version ?? 0);
  const setupOrigin = useRef({ applicationRef, systemRef: system?.system_ref });
  setupOrigin.current = { applicationRef, systemRef: system?.system_ref };
  const setupAction = useMutation({ mutationFn: async (origin: { applicationRef: string; systemRef: string; body: BuildSetupInput; isCurrentSession: () => boolean }) => {
    if (!origin.isCurrentSession()) throw new Error("Your session changed. Review a fresh delivery setup.");
    return api.saveBuildSetup(origin.systemRef, origin.body);
  }, onSuccess: async (_result, origin) => {
    const current = () => mounted.current && origin.isCurrentSession()
      && setupOrigin.current.applicationRef === origin.applicationRef && setupOrigin.current.systemRef === origin.systemRef;
    if (!current()) return;
    await queryClient.invalidateQueries({ queryKey: ["build-setup", origin.applicationRef, origin.systemRef] });
    if (current()) { setSetupDocument(undefined); setSetupEditVersion(undefined); setNotice("Delivery setup applied. New CI runs bind this configuration and its required evidence."); }
  }, onError: async (error, origin) => {
    if (mounted.current && origin.isCurrentSession() && setupOrigin.current.applicationRef === origin.applicationRef
      && setupOrigin.current.systemRef === origin.systemRef && error instanceof api.ApiError && error.status === 409)
      await queryClient.invalidateQueries({ queryKey: ["build-setup", origin.applicationRef, origin.systemRef] });
  } });
  const canModify = Boolean(system && canEdit && !inputError && visual);
  const agent = visual?.agents.find(item => item.agent_ref === selectedAgentRef) ?? visual?.agents[0];
  const edge = visual?.edges.find(item => item.edge_ref === selectedEdgeRef) ?? visual?.edges[0];
  const candidateList = candidateQuery.data?.filter(item => item.state === "certified" && item.system_ref === system?.system_ref) ?? [];
  const candidate = candidateList.find(item => item.candidate_ref === candidateRef) ?? candidateList[0];
  const targets = targetQuery.data?.filter(item => item.application_ref === applicationRef) ?? [];
  const target = targets.find(item => item.target_ref === targetRef) ?? targets[0];
  const currentNomination = nominations.data?.find(item => item.candidate_ref === candidate?.candidate_ref && item.target_ref === target?.target_ref);
  const activeProfileRef = governance.data?.active_control_profile_ref, activeDigest = governance.data?.active_control_profile_digest;
  const activeMatches = Boolean(system && activeProfileRef && system.control_profile_ref === activeProfileRef && system.control_profile_digest === activeDigest);
  const focusedConfig = buildFocusConfig(visual, ability, { agentRef: agent?.agent_ref, edgeRef: edge?.edge_ref });
  const abilityTitle = abilities.find(item => item.id === ability)!.title;
  const focusedText = abilityDocument ?? JSON.stringify(focusedConfig ?? {}, null, 2);
  function edit(value: api.AgenticSystem) { setDocument(JSON.stringify(value, null, 2)); setNotice(""); setValidation(undefined); setAbilityDocument(undefined); setAbilityError(""); action.reset(); }
  function selectAbility(value: BuildAbility, agentRef?: string, edgeRef?: string) {
    if (abilityError) { setNotice("Correct the capability JSON before selecting another item. Your text is preserved."); return; }
    setAbility(value); setAbilityDocument(undefined);
    if (agentRef !== undefined) setSelectedAgentRef(agentRef);
    if (edgeRef !== undefined) setSelectedEdgeRef(edgeRef);
  }
  function editFocused(text: string) {
    setAbilityDocument(text); setNotice(""); setValidation(undefined); action.reset();
    if (!visual || !focusedConfig) { setAbilityError("Select an agent or connection before editing its configuration."); return; }
    const result = applyBuildFocusJSON(visual, ability, text, { agentRef: agent?.agent_ref, edgeRef: edge?.edge_ref });
    if (!result.value) { setAbilityError(result.error); return; }
    edit(result.value); setAbilityDocument(text); setAbilityError("");
  }
  function editAgent(field: string, value: unknown) {
    if (!visual || !agent) return;
    edit({ ...visual, agents: visual.agents.map(item => item.agent_ref === agent.agent_ref ? { ...item, [field]: value } : item) });
  }
  function editEdge(field: string, value: unknown) {
    if (!visual || !edge) return;
    edit({ ...visual, edges: visual.edges.map(item => item.edge_ref === edge.edge_ref ? { ...item, [field]: value } : item) });
  }
  useEffect(() => { setDocument(undefined); setNotice(""); setValidation(undefined); setJobRef(""); setSelectedAgentRef(""); setSelectedEdgeRef(""); setCandidateRef(""); setTargetRef(""); setAbilityDocument(undefined); setAbilityError(""); setLockedCapabilityId(undefined); setSetupDocument(undefined); setSetupEditVersion(undefined); }, [applicationRef, system?.system_ref]);
  useEffect(() => { setStage(requestedStage); }, [applicationRef, requestedStage]);
  useEffect(() => { setStarterEdits({}); }, [applicationRef, system?.system_ref, text, setupQuery.data?.setup?.digest]);
  useEffect(() => { if (assistant.proposal?.section === "build") setStage("setup"); }, [assistant.proposal]);
  const action = useMutation({ mutationFn: async (operation: string) => {
    if (!system) throw new Error("Select an adopted system first."); setNotice("");
    if (operation === "save") {
      if (inputError) throw new Error(inputError);
      await api.saveSystem(input.value); setDocument(undefined); setValidation(undefined); setAbilityDocument(undefined); setAbilityError("");
      await queryClient.invalidateQueries({ queryKey: ["systems"] }); setNotice("System manifest saved.");
    } else if (operation === "bind") {
      if (!activeProfileRef) throw new Error("Ask an administrator to activate a Control profile first.");
      await api.api(`/v1/build/systems/${encodeURIComponent(system.system_ref)}/bind-control`, { method: "POST", body: JSON.stringify({ profile_ref: activeProfileRef }) });
      await queryClient.invalidateQueries({ queryKey: ["systems"] }); setValidation(undefined); setNotice("System bound to the active Control profile.");
    } else if (operation === "validate") setValidation(await api.validateSystem(system.system_ref));
    else if (operation === "nominate") {
      if (!candidate || !target) throw new Error("Select a certified candidate and an execution target.");
      await api.nominateCandidate(candidate.candidate_ref, target.target_ref);
      await queryClient.invalidateQueries({ queryKey: ["build-nominations"] });
      await queryClient.invalidateQueries({ queryKey: ["deployment-nominations"] });
      setNotice("Candidate nominated for execution. An operator must review, promote, and execute it.");
    } else {
      const result = await api.submitSystemToCI(system, setupQuery.data?.setup?.digest); setJobRef(result.job.job_ref);
      await queryClient.invalidateQueries({ queryKey: ["candidates"] });
      await queryClient.invalidateQueries({ queryKey: ["build-candidates"] });
    }
  }});
  const working = action.isPending || setupAction.isPending;
  const endpoints = [...(visual?.entry_boundaries ?? []), ...(visual?.agents.map(item => item.agent_ref) ?? [])];
  const starterFiles = system && !inputError ? { ...buildStarterFiles(input.value as api.AgenticSystem, setupQuery.data?.setup ?? null, setupQuery.data), ...starterEdits } : {};
  const lockedControls = <SpaceBetween size="m"><div className="locked-capability-strip" role="group" aria-label="Inspect locked capabilities" tabIndex={0}>{CONTROL_CAPABILITIES.map(item => {
    const status = !governance.data ? governance.isLoading ? "Loading" : "Unavailable"
      : referenceList(governance.data.controls[item.field as keyof typeof governance.data.controls]).length ? "Bound" : "Unbound";
    return <button type="button" key={item.id} disabled={!governance.data} aria-label={`Inspect locked controls: ${item.title} ${status}`} aria-pressed={lockedCapabilityId === item.id} onClick={() => setLockedCapabilityId(previous => previous === item.id ? undefined : item.id)}><CapabilityIcon capability={item} /><span>{item.title}</span>{" "}<small>{status}</small></button>;
  })}</div>{lockedCapability && <section className="locked-capability-detail" aria-label={`Locked ${lockedCapability.title} binding details`}><div><LockMark /><strong>{lockedCapability.title} · read only</strong></div><BoundReferences values={referenceList(governance.data?.controls[lockedCapability.field as keyof typeof governance.data.controls])} /><HarnessRelations capability={lockedCapability} /></section>}</SpaceBetween>;
  function downloadBundle() {
    if (!system || inputError) return;
    const bundle = {
      schema_version: "1.0", application_ref: applicationRef,
      system_manifest: input.value, delivery_setup: setupQuery.data?.setup ?? null,
      control_binding: { profile_ref: system.control_profile_ref, digest: system.control_profile_digest },
      composition_state: dirty ? "local-draft" : "saved",
      certification_state: "requires-exact-candidate-evidence",
      owner_configuration_digest: setupQuery.data?.owner_configuration_digest ?? null,
      reviewed_owner_configurations: setupQuery.data?.reviewed_owner_configurations ?? {},
      generated_files: starterFiles,
      starter_state: "local-scaffold-not-submitted-to-ci",
      edited_starter_files: Object.keys(starterEdits),
      runtime_wiring_status: "adopter-wiring-required",
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" }));
    const link = globalThis.document.createElement("a");
    link.href = url; link.download = `aigp-${system.system_ref.replace(/[^a-zA-Z0-9_-]/g, "-")}-bundle.json`;
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const manifestPane = <CodePane title="Generated configuration" subtitle="Editable system manifest">
          <SpaceBetween size="m">
            <FormField label={`${abilityTitle} configuration`} errorText={abilityError}><Textarea ariaLabel={`${abilityTitle} configuration`} rows={8} value={focusedText} disabled={!canEdit || working || Boolean(manifestError) || !focusedConfig} onChange={({ detail }) => editFocused(detail.value)} /></FormField>
            <FormField label="System manifest" errorText={manifestError}><Textarea ariaLabel="System manifest" rows={6} value={text} disabled={!canEdit || working} onChange={({ detail }) => { setDocument(detail.value); setAbilityDocument(undefined); setAbilityError(""); setNotice(""); setValidation(undefined); action.reset(); }} /></FormField>
            <Button disabled={!canEdit || !!inputError || working} loading={working && action.variables === "save"} onClick={() => action.mutate("save")}>Save manifest</Button>
            <div className="configuration-lock-note"><LockMark /><span>Application, environment, and active Control bindings are locked in both visual and JSON editors.</span></div>
          </SpaceBetween>
        </CodePane>;
  return <div className="studio-layout"><SpaceBetween size="l">
    <Header variant="h1" description="Compose under locked controls. Certify in CI. Nominate for an operator.">Build a system</Header>
    <ErrorMessage error={systemQuery.error ?? governance.error ?? candidateQuery.error ?? targetQuery.error ?? nominations.error ?? setupQuery.error ?? setupAction.error ?? action.error} retry={systemQuery.error || governance.error || candidateQuery.error || targetQuery.error || nominations.error || setupQuery.error ? () => { void systemQuery.refetch(); void governance.refetch(); void candidateQuery.refetch(); void targetQuery.refetch(); void nominations.refetch(); if (system) void setupQuery.refetch(); } : undefined} />
    {!!notice && <Alert type="info">{notice}</Alert>}
    {assistant.proposal?.section === "build" && <Container header={<Header variant="h2">Review helper proposal</Header>}><SpaceBetween size="m"><pre className="bundle-code">{JSON.stringify(assistant.proposal.proposed_configuration, null, 2)}</pre><SpaceBetween direction="horizontal" size="s"><Button disabled={!canEdit || working || !setupQuery.data} onClick={() => {
      if (!setupQuery.data) return;
      if (assistant.proposal!.application_ref !== applicationRef || assistant.proposal!.system_ref !== system?.system_ref
        || assistant.proposal!.system_digest !== setupQuery.data.selected_system_digest
        || assistant.proposal!.build_setup_digest !== (setupQuery.data.setup?.digest ?? null)
        || assistant.proposal!.governance_digest !== (governance.data?.digest ?? null)) {
        setNotice("This helper proposal belongs to a different system, delivery setup or Control baseline. Request a fresh proposal for the selected system."); return;
      }
      const proposed = { ...setupInput(setupQuery.data), ...assistant.proposal!.proposed_configuration };
      const error = buildSetupError(proposed, setupQuery.data, setupQuery.data.setup?.version ?? 0);
      if (error) { setNotice(`Helper proposal cannot be applied: ${error}`); return; }
      setSetupEditVersion(setupQuery.data.setup?.version ?? 0); setSetupDocument(JSON.stringify(proposed, null, 2)); setStage("setup"); assistant.clear(); setNotice("Helper proposal added to the local delivery draft. Review it, then Apply delivery setup.");
    }}>Apply proposal to local draft</Button><Button onClick={assistant.clear}>Dismiss proposal</Button></SpaceBetween></SpaceBetween></Container>}
    {dirty && <Alert type="info">Save your manifest edits before binding controls, validating, or submitting to CI.</Alert>}
    {validation && <Alert type={validation.valid ? "success" : "error"}>{validation.valid ? "System validation passed. CI will run the adoption's required checks." : `System validation failed. ${validation.findings.map(item => item.message).join("; ")}`}</Alert>}
    {systemOptions.length > 1 && <FormField label="Agent system"><Select ariaLabel="Agent system" disabled={working} selectedOption={system ? { value: system.system_ref, label: system.system_ref } : null} options={systemOptions.map(item => ({ value: item.system_ref, label: item.system_ref }))} onChange={({ detail }) => setSelectedSystemRef(detail.selectedOption.value ?? "")} /></FormField>}
    <GovernanceRelationship version={governance.data?.version} profileRef={governance.data?.active_control_profile_ref} systemRef={system?.system_ref} />
    <div className="build-stage-navigation-frame">
    <Button variant="icon" iconName="angle-left" ariaLabel="Show previous Build stages" disabled={!stageScroll.before} onClick={() => stageNavigation.current?.scrollBy({ left: -240, behavior: "smooth" })} />
    <nav ref={stageNavigation} className="build-stage-navigation" aria-label="Build workflow">{[
      ["inherited", "Inherited controls"], ["setup", "Use case and delivery"], ["compose", "Compose"], ["certify", "CI and evaluations"], ["bundle", "Review bundle"], ["nominate", "Nominate"],
    ].map(([id, label]) => <button type="button" key={id} aria-pressed={stage === id} aria-current={stage === id ? "step" : undefined} disabled={working || Boolean(abilityError)} onFocus={event => event.currentTarget.scrollIntoView({ block: "nearest", inline: "nearest" })} onClick={() => setStage(id)}>{label}</button>)}</nav>
    <Button variant="icon" iconName="angle-right" ariaLabel="Show next Build stages" disabled={!stageScroll.after} onClick={() => stageNavigation.current?.scrollBy({ left: 240, behavior: "smooth" })} />
    </div>
    {stage !== "inherited" && <ExpandableSection headerText="Inspect inherited controls">{lockedControls}</ExpandableSection>}
    {stage === "inherited" && <Container header={<Header variant="h2">Universal controls (locked)</Header>}>
      <SpaceBetween size="m">
        <div className="universal-binding"><LockMark /><div><strong>{activeMatches ? "Bound to the active Control profile" : "Control binding needs attention"}</strong><div><Ref value={system?.control_profile_ref} /></div></div><StatusIndicator type={activeMatches ? "success" : "warning"}>{activeMatches ? "Current binding" : "Rebind before CI"}</StatusIndicator></div>
        {lockedControls}
        <ExpandableSection headerText="Inspect universal control bindings"><dl className="control-binding-details">{CONTROL_CAPABILITIES.map(item => <div key={item.id}><dt>{item.title}</dt><dd><Ref value={referenceList(governance.data?.controls[item.field as keyof typeof governance.data.controls]).join(", ") || undefined} /></dd></div>)}</dl><p>These are immutable platform bindings in Build. Agent requirements below describe the workload; your adopter evaluates their rules.</p></ExpandableSection>
      </SpaceBetween>
    </Container>}
    {(systemQuery.isLoading || governance.isLoading) && <Spinner />}
    {!system && !systemQuery.isLoading && !systemQuery.error && <Empty>No system is adopted for this application.</Empty>}
    {system && <>
      {stage === "setup" && setupQuery.isLoading && <Spinner />}
      {stage === "setup" && setupQuery.data && <><DeliverySetupEditor view={setupQuery.data} pending={working} canEdit={canEdit} text={setupText} error={setupChanged ? "Delivery setup changed. Reload it before applying." : setupError} onChange={value => { setSetupEditVersion(previous => previous ?? setupQuery.data?.setup?.version ?? 0); setSetupDocument(value); setupAction.reset(); setNotice(""); }} onApply={() => {
        if (system && setupQuery.data && !setupError && !setupChanged) setupAction.mutate({ applicationRef, systemRef: system.system_ref, body: JSON.parse(setupText) as BuildSetupInput, isCurrentSession: session.isCurrentSession });
      }} onReload={() => { setSetupDocument(undefined); setSetupEditVersion(undefined); setupAction.reset(); void setupQuery.refetch(); }} /></>}
      {stage === "compose" && <>
      <div><Box variant="awsui-key-label">Composition workflow</Box><Lifecycle items={["Compose", "Validate", "Certify in CI", "Nominate"]} label="Composition workflow" /></div>
      <div className="build-studio">
        <div className="build-workbench">
          <Container header={<Header variant="h2" actions={<div className="build-topology-actions"><Button disabled={!activeProfileRef || !canEdit || dirty || working} onClick={() => action.mutate("bind")}>Bind active controls</Button><Button disabled={!canTest || dirty || working} onClick={() => action.mutate("validate")}>Validate system</Button><Button variant="primary" disabled={!canSubmit || dirty || setupDirty || !setupQuery.data?.setup || working} loading={working && action.variables === "ci"} onClick={() => action.mutate("ci")}>Submit to CI</Button></div>}>System topology</Header>}>
            {visual && <EnterpriseTopology system={visual} inheritedGatewayRefs={setupQuery.data?.inherited_gateway_refs ?? []} disabled={!canModify || working} selectedAgentRef={agent?.agent_ref} selectedEdgeRef={ability === "connections" ? edge?.edge_ref : undefined} onChange={edit} onSelectAgent={ref => selectAbility("agents", ref)} onSelectEdge={ref => selectAbility("connections", undefined, ref)} onSelectBoundary={() => selectAbility("boundaries")} />}
          </Container>
          <Container header={<Header variant="h2">Build capabilities</Header>}>
            <Tabs activeTabId={ability} i18nStrings={{ scrollLeftAriaLabel: "Show previous build capabilities", scrollRightAriaLabel: "Show next build capabilities" }} onChange={({ detail }) => selectAbility(detail.activeTabId as BuildAbility)} tabs={abilities.map(item => ({ id: item.id, label: item.title, content: <Box color="text-body-secondary">{item.description}</Box> }))} />
            <div className="ability-editor">
              {ability === "agents" && <SpaceBetween size="m">
                <div className="agent-picker">{visual?.agents.map(item => <button key={item.agent_ref} type="button" aria-label={`Select agent ${item.agent_ref}`} aria-pressed={item.agent_ref === agent?.agent_ref} className={item.agent_ref === agent?.agent_ref ? "selected" : ""} onClick={() => selectAbility("agents", item.agent_ref)}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><rect x="4" y="6" width="16" height="14" rx="3" /><path d="M12 6V3M9 12h.1M15 12h.1M9 16h6" /></svg><span>{item.agent_ref}</span></button>)}</div>
                {agent ? <><AgentProfiles agent={agent} disabled={!canModify || working} onChange={editAgent} /><LinesEditor label="Agent capability references" values={agent.capability_refs ?? []} disabled={!canModify || working} onChange={value => editAgent("capability_refs", value)} /><Button disabled={!canModify || working} iconName="remove" onClick={() => { if (!visual || !agent) return; if (visual.edges.some(item => item.source_ref === agent.agent_ref || item.target_ref === agent.agent_ref || item.verifier_agent_ref === agent.agent_ref)) { setNotice("Remove this agent's connections and verifier bindings before removing the agent."); return; } edit({ ...visual, agents: visual.agents.filter(item => item.agent_ref !== agent.agent_ref) }); setSelectedAgentRef(""); }}>Remove selected agent</Button></> : <Empty>Add an agent, then configure its workload references.</Empty>}
                <Button iconName="add-plus" disabled={!canModify || working} onClick={() => {
                  if (!visual) return;
                  const ref = `agent:${crypto.randomUUID()}`;
                  const added: api.AgentBinding = { agent_ref: ref, capability_refs: [], context_profile_ref: "", identity_requirement_ref: "", inference_requirement_ref: "", input_contract_ref: "", memory_profile_ref: null, output_contract_ref: "", prompt_bundle_ref: "", registry_manifest_ref: "", runtime_requirement_ref: "" };
                  edit({ ...visual, agents: [...visual.agents, added] }); setSelectedAgentRef(ref);
                }}>Add agent</Button>
              </SpaceBetween>}
              {ability === "connections" && <SpaceBetween size="m">
                <FormField label="Connection"><Select ariaLabel="Connection" selectedOption={edge ? { value: edge.edge_ref, label: `${edge.operation || "Unconfigured"} · ${edge.edge_ref}` } : null} options={visual?.edges.map(item => ({ value: item.edge_ref, label: `${item.operation || "Unconfigured"} · ${item.edge_ref}` })) ?? []} onChange={({ detail }) => selectAbility("connections", undefined, detail.selectedOption.value ?? "")} /></FormField>
                {edge ? <><AbilityFlow nodes={[{ title: "Source", detail: edge.source_ref }, { title: edge.operation || "Operation not configured", detail: edge.authorization_action || "Authority not configured" }, { title: "Destination", detail: edge.target_ref }]} /><div className="connection-route">{["source_ref", "target_ref"].map((field, index) => <FormField label={index ? "Destination node" : "Source node"} key={field}><Select ariaLabel={index ? "Destination node" : "Source node"} disabled={!canModify || working} selectedOption={{ value: edge[field as "source_ref" | "target_ref"], label: edge[field as "source_ref" | "target_ref"] }} options={endpoints.map(ref => ({ value: ref, label: ref }))} onChange={({ detail }) => editEdge(field, detail.selectedOption.value)} /></FormField>)}</div><ConnectionProfiles edge={edge} agentRefs={visual?.agents.map(item => item.agent_ref) ?? []} disabled={!canModify || working} onChange={editEdge} /><LinesEditor label="Connection context fields" values={edge.context_fields ?? []} disabled={!canModify || working} onChange={value => editEdge("context_fields", value)} /><Button iconName="remove" disabled={!canModify || working} onClick={() => { if (visual) edit({ ...visual, edges: visual.edges.filter(item => item.edge_ref !== edge.edge_ref) }); setSelectedEdgeRef(""); }}>Remove selected connection</Button></> : <Empty>Connect an entry boundary or agent to another agent.</Empty>}
                <Button iconName="add-plus" disabled={!canModify || !endpoints.length || working} onClick={() => {
                  if (!visual) return;
                  const ref = `edge:${crypto.randomUUID()}`;
                  const added: api.SystemEdge = { edge_ref: ref, source_ref: endpoints[0], target_ref: visual.agents[0]?.agent_ref ?? endpoints[0], operation: "", authorization_action: "", input_contract_ref: "", output_contract_ref: "", context_fields: [], max_iterations: null, termination_condition_ref: null, verifier_agent_ref: null };
                  edit({ ...visual, edges: [...visual.edges, added] }); setSelectedEdgeRef(ref);
                }}>Add connection</Button>
              </SpaceBetween>}
              {ability === "evaluation" && <SpaceBetween size="m"><AbilityFlow nodes={[{ title: "Agent system", detail: system.system_ref }, { title: "Evaluation profiles", detail: `${visual?.evaluation_profile_refs.length ?? 0} configured` }, { title: "CI certification" }]} /><ProfileBand title="Required evaluations" harnesses={[["evaluation", "Evaluation"], ["testing", "Testing"], ["ci", "CI"]]}><LinesEditor label="Evaluation profile references" values={visual?.evaluation_profile_refs ?? []} disabled={!canModify || working} onChange={value => visual && edit({ ...visual, evaluation_profile_refs: value })} /></ProfileBand></SpaceBetween>}
              {ability === "runtime" && <SpaceBetween size="m"><AbilityFlow nodes={[{ title: "Workload", detail: system.system_ref }, { title: "Runtime requirements", detail: `${visual?.runtime_requirements.length ?? 0} configured` }, { title: "Adopter runtime" }]} /><ProfileBand title="Execution requirements" harnesses={[["agentcore_runtime", "Runtime"], ["inference", "Inference"], ["routing", "Routing"]]}><LinesEditor label="Runtime requirement references" values={visual?.runtime_requirements ?? []} disabled={!canModify || working} onChange={value => visual && edit({ ...visual, runtime_requirements: value })} /></ProfileBand></SpaceBetween>}
              {ability === "boundaries" && <SpaceBetween size="m"><AbilityFlow nodes={[{ title: "Entry boundaries", detail: `${visual?.entry_boundaries.length ?? 0} configured` }, { title: "Agent system", detail: system.system_ref }, { title: "Output contracts", detail: `${visual?.output_contract_refs.length ?? 0} configured` }]} /><ProfileBand title="External interface" harnesses={[["contracts", "Contracts"], ["gateway", "Gateway"]]}><SpaceBetween size="m"><LinesEditor label="Entry boundary references" values={visual?.entry_boundaries ?? []} disabled={!canModify || working} onChange={value => visual && edit({ ...visual, entry_boundaries: value })} /><LinesEditor label="System output contract references" values={visual?.output_contract_refs ?? []} disabled={!canModify || working} onChange={value => visual && edit({ ...visual, output_contract_refs: value })} /></SpaceBetween></ProfileBand></SpaceBetween>}
            </div>
          </Container>
        </div>
        {manifestPane}
      </div>
      </>}
      {stage === "bundle" && <SpaceBetween size="l"><Lifecycle items={["Generated manifest", "Save composition", "Exact CI artifact", "Signed candidate", "Nominate", "Operator deployment"]} label="Bundle to deployment lifecycle" /><Container header={<Header variant="h2" description="Review the applied delivery intent, system composition and universal bindings before nomination." actions={<Button iconName="download" disabled={!!inputError || working} onClick={downloadBundle}>Download configuration bundle</Button>}>Configuration bundle</Header>}><div className="candidate-lineage"><div><Box variant="awsui-key-label">Delivery setup</Box><Ref value={setupQuery.data?.setup?.digest} /></div><div><Box variant="awsui-key-label">Control profile</Box><Ref value={system.control_profile_ref} /></div><div><Box variant="awsui-key-label">System version</Box>{system.version}</div></div><ExpandableSection headerText="Applied delivery configuration"><pre className="bundle-code">{JSON.stringify(setupQuery.data?.setup ?? {}, null, 2)}</pre></ExpandableSection></Container>
        <Container header={<Header variant="h2" description="Run the local SDK composition inspection, then complete the enterprise adapters. Starter edits require new exact-source CI evidence.">Editable starter files</Header>}>
          <SpaceBetween size="m"><FormField label="Bundle file"><Select ariaLabel="Bundle file" selectedOption={{ value: bundleFile, label: bundleFile }} options={Object.keys(starterFiles).map(value => ({ value, label: value }))} onChange={({ detail }) => setBundleFile(detail.selectedOption.value ?? "app.py")} /></FormField>
            <FormField label={`Generated ${bundleFile}`} description={editableStarterFiles.includes(bundleFile) ? "Editable local source. It has not been submitted to CI." : "Bound configuration. Edit it through the governed setup and composition editors."}><Textarea ariaLabel={`Generated ${bundleFile}`} rows={14} value={starterFiles[bundleFile as keyof typeof starterFiles] ?? ""} readOnly={!editableStarterFiles.includes(bundleFile)} disabled={!canEdit || working || Boolean(inputError)} onChange={({ detail }) => { if (editableStarterFiles.includes(bundleFile)) setStarterEdits(previous => ({ ...previous, [bundleFile]: detail.value })); }} /></FormField>
            <Alert type="info">The starter inspects installed SDK composition. Runtime, identity, policy, budget and telemetry require adopter wiring. These files do not execute or deploy an agent and are not part of an existing signed candidate.</Alert>
          </SpaceBetween>
        </Container>{manifestPane}</SpaceBetween>}
      {stage === "certify" && <Container header={<Header variant="h2">Certification requirements</Header>}><SpaceBetween size="m"><div className="candidate-lineage"><div><Box variant="awsui-key-label">Setup digest</Box><Ref value={setupQuery.data?.setup?.digest} /></div><div><Box variant="awsui-key-label">Required CI gates</Box><BoundReferences values={setupQuery.data?.setup?.required_gate_refs ?? setupQuery.data?.mandatory_gate_refs ?? []} /></div><div><Box variant="awsui-key-label">Required evaluations</Box><BoundReferences values={setupQuery.data?.setup?.evaluation_profile_refs ?? setupQuery.data?.mandatory_evaluation_profile_refs ?? []} /></div></div><SpaceBetween direction="horizontal" size="s"><Button disabled={!canTest || dirty || setupDirty || working} onClick={() => action.mutate("validate")}>Validate system</Button><Button variant="primary" disabled={!canSubmit || dirty || setupDirty || !setupQuery.data?.setup || working} loading={working && action.variables === "ci"} onClick={() => action.mutate("ci")}>Submit to CI</Button><Button onClick={() => setStage("setup")} disabled={working}>Configure CI requirements</Button></SpaceBetween><Box color="text-body-secondary">Certification checks the saved system and applied delivery setup. Inherited gates cannot be disabled.</Box></SpaceBetween></Container>}
      {!!jobRef && <Container header={<Header variant="h2">CI run</Header>}><JobDetail jobRef={jobRef} /></Container>}
      {stage === "nominate" && <Container header={<Header variant="h2" description="Hand a certified candidate to an execution operator.">Certified for nomination</Header>}>
        <SpaceBetween size="m">
          {candidateQuery.isLoading && <Spinner />}
          {!candidateList.length && !candidateQuery.isLoading && !candidateQuery.error && <Empty>Submit this system to CI to produce a certified candidate.</Empty>}
          {!!candidateList.length && <><AbilityFlow nodes={[{ title: "Certified candidate", detail: candidate?.candidate_ref }, { title: "Nomination target", detail: target?.display_name }, { title: "Operator review" }]} /><div className="nomination-form"><FormField label="Certified candidate"><Select ariaLabel="Certified candidate" disabled={working} selectedOption={candidate ? { value: candidate.candidate_ref, label: candidate.candidate_ref } : null} options={candidateList.map(item => ({ value: item.candidate_ref, label: item.candidate_ref }))} onChange={({ detail }) => setCandidateRef(detail.selectedOption.value ?? "")} /></FormField><FormField label="Nomination target"><Select ariaLabel="Nomination target" disabled={working} selectedOption={target ? { value: target.target_ref, label: target.display_name } : null} options={targets.map(item => ({ value: item.target_ref, label: item.display_name, description: item.environment }))} onChange={({ detail }) => setTargetRef(detail.selectedOption.value ?? "")} /></FormField></div>
            {candidate && <div className="candidate-lineage"><div><Box variant="awsui-key-label">System digest</Box><Ref value={candidate.system_digest} /></div><div><Box variant="awsui-key-label">Control profile</Box><Ref value={candidate.control_profile_ref} /></div><div><Box variant="awsui-key-label">Source revision</Box><Ref value={candidate.source_revision} /></div></div>}
            {currentNomination ? <StatusIndicator type="success">Nominated for execution</StatusIndicator> : <Button variant="primary" disabled={!canNominate || !candidate || !target || working} loading={working && action.variables === "nominate"} onClick={() => action.mutate("nominate")}>Nominate for execution</Button>}
          </>}
        </SpaceBetween>
      </Container>}
      {stage !== "nominate" && <div className="build-stage-footer"><Button variant="primary" disabled={working || !!abilityError} onClick={() => { const stages = ["inherited", "setup", "compose", "certify", "bundle", "nominate"]; setStage(stages[stages.indexOf(stage) + 1] ?? "nominate"); }}>Continue to {({ inherited: "use case and delivery", setup: "composition", compose: "CI and evaluations", certify: "bundle review", bundle: "nomination" } as Record<string, string>)[stage]}</Button></div>}
    </>}
  </SpaceBetween></div>;
}
