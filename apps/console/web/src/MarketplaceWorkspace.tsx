// Blueprint catalogue: reuse reviewed assets under the selected application's controls.
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Alert, Badge, Box, Button, ColumnLayout, Container, ExpandableSection, FormField, Header, Input, Select, SpaceBetween, StatusIndicator, Table, Tabs, Textarea } from "@cloudscape-design/components";
import * as market from "./marketplaceApi";
import * as api from "./api";
import { ErrorMessage, Ref, usePermission, useScope } from "./ui";
import { useAssistantReview } from "./AssistantReview";
import "./MarketplaceWorkspace.css";

const states = ["draft", "submitted", "quarantined", "approved", "deprecated", "revoked"];
const kinds = ["project_template", "component", "workflow", "evaluation_pack", "configuration_pack", "framework_adapter"];
const label = (value: string) => value.replaceAll("_", " ");
function AssetStatus({ state }: { state: string }) {
  return <StatusIndicator type={state === "approved" ? "success" : state === "revoked" ? "error" : state === "deprecated" || state === "quarantined" ? "warning" : "pending"}>{label(state)}</StatusIndicator>;
}
function Journey() {
  return <ol className="marketplace-journey" aria-label="Governed reuse lifecycle">
    {["Inspect version", "Generate and edit", "Certify source", "Nominate", "Operator executes"].map(step => <li key={step}>{step}</li>)}
  </ol>;
}
function AssetDetail({ asset }: { asset: market.Asset }) {
  const manifest = asset.manifest;
  return <SpaceBetween size="m">
    <div className="marketplace-version"><Badge>{label(manifest.kind)}</Badge><strong>{manifest.display_name}</strong><span>Version {manifest.version}</span><AssetStatus state={asset.state} /></div>
    <Box>{manifest.description}</Box>
    <ColumnLayout columns={2}>
      <div><Box variant="awsui-key-label">Publisher / owner</Box><Ref value={manifest.publisher_ref} /><Ref value={manifest.owner_ref} /></div>
      <div><Box variant="awsui-key-label">Compatibility</Box><Box>AIGP {manifest.compatibility.sdk_releases.join(", ")}</Box><Box>{manifest.compatibility.runtime_refs.join(", ")}</Box></div>
    </ColumnLayout>
    <ExpandableSection headerText="Dependencies and bindings">
      <SpaceBetween size="s"><div className="marketplace-binding-list">{manifest.required_binding_kinds.map(binding => <Badge key={binding}>{label(binding)}</Badge>)}</div>
        {manifest.dependencies.length ? <ul>{manifest.dependencies.map(item => <li key={`${item.asset_ref}:${item.version}`}><Ref value={item.asset_ref} /> {item.version} · {item.optional ? "Optional integration" : "Required"}<Ref value={item.manifest_digest} /></li>)}</ul> : <Box>No external asset dependencies declared.</Box>}
        <Box variant="awsui-key-label">Required gates</Box>{manifest.required_gate_refs.map(ref => <Ref value={ref} key={ref} />)}
      </SpaceBetween>
    </ExpandableSection>
    <ExpandableSection headerText="Provenance, support and review">
      <SpaceBetween size="s"><Ref value={asset.manifest_digest} /><Ref value={manifest.artifact.digest} />
        <Ref value={manifest.provenance.source_repository_ref} /><Ref value={manifest.provenance.source_revision} />
        <Ref value={manifest.provenance.signature_ref} /><Ref value={manifest.provenance.attestation_ref} />
        <Box>License: {manifest.license_ref}. Support: {manifest.support_ref}.</Box>
        {asset.verification ? <><Box>Evidence: {label(asset.verification.validation_scope)}. Valid until {new Date(asset.verification.expires_at).toLocaleString()}.</Box>
          <div className="marketplace-binding-list">{asset.verification.checks.map(check => <Badge color="green" key={check}>{check}</Badge>)}</div></> : <Box>Independent signature, provenance, dependency, vulnerability, license and test verification is required before reuse.</Box>}
        <Box>{manifest.release_notes}</Box>
      </SpaceBetween>
    </ExpandableSection>
    <ExpandableSection headerText="Exact version manifest"><pre className="marketplace-code">{JSON.stringify(manifest, null, 2)}</pre></ExpandableSection>
  </SpaceBetween>;
}

// The catalogue screen: browse assets, edit drafts of a project's source, then Apply.
export function MarketplaceWorkspace() {
  const scope = useScope(), cache = useQueryClient(), assistant = useAssistantReview();
  const canRead = usePermission("marketplace:read"), canPublish = usePermission("marketplace:publish"), canReview = usePermission("marketplace:review");
  const canDownload = usePermission("marketplace:download"), hasGeneration = usePermission("marketplace:generate");
  const canBuild = usePermission("build:edit"), canSubmit = usePermission("build:submit-ci");
  const canGenerate = hasGeneration && canBuild && canDownload, canBind = canGenerate && canSubmit;
  const canonical = /^application:[A-Za-z0-9_.:-]+$/.test(scope.applicationRef) && /^environment:[A-Za-z0-9_.:-]+$/.test(scope.environmentRef);
  const [tab, setTab] = useState("catalogue"), [stateFilter, setStateFilter] = useState(""), [kindFilter, setKindFilter] = useState(""), [ownerFilter, setOwnerFilter] = useState(""), [cursor, setCursor] = useState("");
  const [selectedRef, setSelectedRef] = useState(""), [systemRef, setSystemRef] = useState(""), [adapterRef, setAdapterRef] = useState("adapter:aigp-callable@1");
  const [projectName, setProjectName] = useState(""), [parameters, setParameters] = useState<Record<string, string>>({});
  const [generationRef, setGenerationRef] = useState(""), [projectCursor, setProjectCursor] = useState(""), [files, setFiles] = useState<market.File[]>(), [filePath, setFilePath] = useState("application.py");
  const [sourceRevision, setSourceRevision] = useState(""), [sourceDigest, setSourceDigest] = useState(""), [previousGeneration, setPreviousGeneration] = useState("");
  const [publisherText, setPublisherText] = useState(""), [reason, setReason] = useState(""), [notice, setNotice] = useState(""), [localError, setLocalError] = useState<Error | null>(null);
  const options = useQuery({ queryKey: ["marketplace-options", scope.applicationRef, scope.environmentRef],
    queryFn: () => market.options(scope.applicationRef, scope.environmentRef), enabled: canonical && canRead });
  const queryUrl = canonical ? market.catalogueUrl(scope.applicationRef, scope.environmentRef, { state: stateFilter, kind: kindFilter, owner: ownerFilter, cursor }) : "";
  const catalogue = useQuery({ queryKey: ["marketplace-catalogue", scope.applicationRef, scope.environmentRef, queryUrl], queryFn: () => market.catalogue(queryUrl), enabled: canonical && canRead });
  const projects = useQuery({ queryKey: ["marketplace-projects", scope.applicationRef, scope.environmentRef, projectCursor],
    queryFn: () => market.projects(market.generationUrl(scope.applicationRef, scope.environmentRef, projectCursor)), enabled: canonical && canRead });
  const project = useQuery({ queryKey: ["marketplace-project", scope.applicationRef, scope.environmentRef, generationRef],
    queryFn: () => market.project(scope.applicationRef, scope.environmentRef, generationRef), enabled: canonical && canDownload && Boolean(generationRef) });
  const selected = catalogue.data?.items.find(item => item.ref === selectedRef);
  const chosenAdapter = options.data?.adapters.find(item => item.adapter_ref === adapterRef);
  const setup = useQuery({ queryKey: ["marketplace-build-setup", scope.applicationRef, systemRef], queryFn: () => api.buildSetup(systemRef), enabled: Boolean(systemRef) && canGenerate });
  const upgrade = useQuery({ queryKey: ["marketplace-upgrade", scope.applicationRef, scope.environmentRef, previousGeneration, selectedRef],
    queryFn: () => api.api<market.Upgrade>(`${market.marketplacePrefix(scope.applicationRef, scope.environmentRef)}/generations/${encodeURIComponent(previousGeneration)}/upgrade?${new URLSearchParams({ asset_version_ref: selectedRef })}`),
    enabled: canonical && canRead && Boolean(previousGeneration) && Boolean(selectedRef) });
  const currentFiles = files ?? (project.data?.edited_files.length ? project.data.edited_files : (project.data?.bundle.files ?? []));
  const currentFile = currentFiles.find(item => item.path === filePath);
  useEffect(() => {
    setSelectedRef(""); setGenerationRef(""); setFiles(undefined); setSystemRef(""); setPublisherText(""); setCursor(""); setProjectCursor(""); setPreviousGeneration(""); setNotice(""); setLocalError(null);
  }, [scope.applicationRef, scope.environmentRef]);
  useEffect(() => {
    assistant.setBuildContext(systemRef && setup.data ? { systemRef, systemDigest: setup.data.selected_system_digest,
      setupDigest: setup.data.setup?.digest ?? null, governanceDigest: setup.data.inherited_controls.digest } : null);
    return () => assistant.setBuildContext(null);
  }, [assistant.setBuildContext, systemRef, setup.data]);
  useEffect(() => { setFiles(undefined); setFilePath("application.py"); setSourceRevision(""); setSourceDigest(""); }, [generationRef]);
  const invalidate = async () => { await cache.invalidateQueries({ queryKey: ["marketplace-catalogue", scope.applicationRef, scope.environmentRef] }); await cache.invalidateQueries({ queryKey: ["marketplace-projects", scope.applicationRef, scope.environmentRef] }); };
  const mutation = useMutation({ mutationFn: async (operation: { type: string; state?: string }) => {
    setLocalError(null); setNotice("");
    const prefix = market.marketplacePrefix(scope.applicationRef, scope.environmentRef);
    if (operation.type === "publish") return { asset: await market.command<market.Asset>(prefix + "/assets", 0, market.checkedPublish(publisherText, options.data!.publishing_actor_ref)) };
    if (operation.type === "lifecycle") {
      if (!selected || !reason.trim()) throw new Error("Select a version and record a review reason.");
      return { asset: await market.command<market.Asset>(`${prefix}/assets/${encodeURIComponent(selected.ref)}/lifecycle`, selected.revision, { state: operation.state, reason }, selected.ref) };
    }
    if (operation.type === "generate") {
      if (!selected || !systemRef || !/^[a-z][a-z0-9_]{0,62}$/.test(projectName)) throw new Error("Select an approved asset, system and a lowercase project name.");
      const values: Record<string, string | number | boolean> = {};
      selected.manifest.parameters.forEach(parameter => {
        const raw = parameters[parameter.name];
        if (raw === undefined || raw === "") { if (parameter.required) throw new Error(`Enter ${parameter.label}.`); return; }
        if (parameter.type === "integer") { const parsed = Number(raw); if (!Number.isSafeInteger(parsed)) throw new Error(`Enter an integer for ${parameter.label}.`); values[parameter.name] = parsed; }
        else if (parameter.type === "boolean") { if (!["true", "false"].includes(raw)) throw new Error(`Select true or false for ${parameter.label}.`); values[parameter.name] = raw === "true"; }
        else values[parameter.name] = raw;
      });
      return { project: await market.command<market.Project>(prefix + "/generations", 0, { asset_version_ref: selected.ref, project_name: projectName,
        system_ref: systemRef, adapter_ref: adapterRef, parameters: values, previous_generation_ref: previousGeneration || null }) };
    }
    if (!project.data) throw new Error("Reload the selected project.");
    if (operation.type === "edit") return { project: await market.command<market.Project>(`${prefix}/generations/${encodeURIComponent(project.data.ref)}`,
      project.data.revision, { files: currentFiles }, project.data.ref, "PATCH") };
    if (operation.type === "bind") {
      if (!sourceRevision.trim() || !/^sha256:[0-9a-f]{64}$/.test(sourceDigest)) throw new Error("Enter the exact checked-out source revision and its SHA-256 artifact digest.");
      if (files) throw new Error("Apply or discard source edits before binding the source revision.");
      return { project: await market.command<market.Project>(`${prefix}/generations/${encodeURIComponent(project.data.ref)}/source`,
        project.data.revision, { source_revision: sourceRevision, source_digest: sourceDigest }, project.data.ref) };
    }
    throw new Error("Select an available action.");
  }, onSuccess: async result => {
    if (result.project) { setGenerationRef(result.project.ref); setFiles(undefined); cache.setQueryData(["marketplace-project", scope.applicationRef, scope.environmentRef, result.project.ref], result.project); setTab("developer"); }
    if (result.asset) setSelectedRef(result.asset.ref);
    setNotice(result.project ? "Project recorded. Review the source and complete the existing Build certification and nomination steps." : "Version lifecycle recorded.");
    await invalidate();
  } });
  const run = (type: string, state?: string) => { setLocalError(null); mutation.mutate({ type, state }); };
  const versionRows = useMemo(() => catalogue.data?.items ?? [], [catalogue.data]);
  if (!canRead) return <Alert type="info">Catalogue access is not granted for this workspace.</Alert>;
  if (!canonical) return <Alert type="info" header="Select an allocated use case">Choose an application environment to inspect its approved catalogue, inherited services and generated projects. Catalogue metadata does not establish runtime health.</Alert>;

  return <SpaceBetween size="l">
    <Header variant="h1" description="Reuse reviewed assets under the selected application's controls. Application projects remain editable; certification and execution retain their normal gates.">Blueprint catalogue</Header>
    <Journey />
    {notice && <Alert type="success" dismissible dismissAriaLabel="Dismiss catalogue confirmation" onDismiss={() => setNotice("")}>{notice}</Alert>}
    <ErrorMessage error={localError ?? mutation.error ?? options.error ?? catalogue.error ?? projects.error ?? project.error ?? setup.error ?? upgrade.error} retry={() => { void options.refetch(); void catalogue.refetch(); void projects.refetch(); }} />
    <Tabs activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)} i18nStrings={{ scrollLeftAriaLabel: "Scroll catalogue tabs left", scrollRightAriaLabel: "Scroll catalogue tabs right" }} tabs={[
      { id: "catalogue", label: "Version catalogue", content: <SpaceBetween size="m">
        <div className="marketplace-filters">
          <FormField label="Lifecycle"><Select selectedOption={{ label: stateFilter ? label(stateFilter) : "All states", value: stateFilter }} options={[{ label: "All states", value: "" }, ...states.map(value => ({ label: label(value), value }))]} onChange={({ detail }) => { setStateFilter(detail.selectedOption.value!); setCursor(""); setSelectedRef(""); }} /></FormField>
          <FormField label="Asset family"><Select selectedOption={{ label: kindFilter ? label(kindFilter) : "All families", value: kindFilter }} options={[{ label: "All families", value: "" }, ...kinds.map(value => ({ label: label(value), value }))]} onChange={({ detail }) => { setKindFilter(detail.selectedOption.value!); setCursor(""); setSelectedRef(""); }} /></FormField>
          <FormField label="Exact owner reference"><Input value={ownerFilter} onChange={({ detail }) => { setOwnerFilter(detail.value); setCursor(""); setSelectedRef(""); }} placeholder="owner:team" /></FormField>
        </div>
        <div className="marketplace-inspect-layout">
          <Container header={<Header variant="h2" counter={`(${versionRows.length} on this page)`}>Scoped versions</Header>}>
            <Table items={versionRows} trackBy="ref" loading={catalogue.isLoading} loadingText="Reading authorized catalogue versions" selectionType="single" selectedItems={selected ? [selected] : []}
              onSelectionChange={({ detail }) => { setSelectedRef(detail.selectedItems[0]?.ref ?? ""); setParameters({}); }} ariaLabels={{ selectionGroupLabel: "Asset versions", itemSelectionLabel: (_data, item) => `Inspect ${item.manifest.display_name} ${item.manifest.version}` }}
              columnDefinitions={[{ id: "name", header: "Asset", cell: item => <SpaceBetween size="xxs"><strong>{item.manifest.display_name}</strong><Box variant="small">{label(item.manifest.kind)}</Box></SpaceBetween> },
                { id: "version", header: "Version", cell: item => item.manifest.version }, { id: "state", header: "Lifecycle", cell: item => <AssetStatus state={item.state} /> }]}
              empty={<Box padding="m"><strong>No versions match this workspace.</strong><p>Publish a reviewed version or change the filters. Assets in other applications are not exposed here.</p></Box>} />
            <SpaceBetween size="s"><Box variant="small">Coverage: {catalogue.data?.coverage ?? "loading"}. Counts apply to this authorized page.</Box>
              <SpaceBetween direction="horizontal" size="s"><Button disabled={!cursor} onClick={() => { setCursor(""); setSelectedRef(""); }}>First page</Button><Button disabled={!catalogue.data?.next_cursor} onClick={() => { setCursor(catalogue.data!.next_cursor!); setSelectedRef(""); }}>Next page</Button></SpaceBetween>
            </SpaceBetween>
          </Container>
          <Container header={<Header variant="h2">Version details</Header>}>{selected ? <SpaceBetween size="m"><AssetDetail asset={selected} />
            {canGenerate && <Button variant="primary" disabled={!["approved", "deprecated"].includes(selected.state)} onClick={() => setTab("developer")}>Use this exact version</Button>}
            {canDownload && <Button onClick={async () => { try {
              const result = await market.exactTemplate(scope.applicationRef, scope.environmentRef, selected.ref, selected.manifest.artifact);
              const blob = new Blob([result], { type: "application/json" }), url = URL.createObjectURL(blob), anchor = document.createElement("a");
              anchor.href = url; anchor.download = "aigp-template.json"; anchor.click(); URL.revokeObjectURL(url);
            } catch (error) { setLocalError(error instanceof Error ? error : new Error("Reload the asset before downloading.")); } }}>Download exact template</Button>}
          </SpaceBetween> : <Box padding="m">Select a version to inspect its compatibility, support, bindings, provenance and review evidence.</Box>}</Container>
        </div>
      </SpaceBetween> },
      { id: "developer", label: "Application projects", content: <SpaceBetween size="m">
        <Container header={<Header variant="h2">Generate under inherited controls</Header>}>
          <SpaceBetween size="m"><ColumnLayout columns={2}>
            <FormField label="Approved asset"><Select selectedOption={selected ? { label: `${selected.manifest.display_name} ${selected.manifest.version}`, value: selected.ref } : null}
              options={versionRows.filter(item => ["approved", "deprecated"].includes(item.state)).map(item => ({ label: `${item.manifest.display_name} ${item.manifest.version}`, value: item.ref }))}
              onChange={({ detail }) => { setSelectedRef(detail.selectedOption.value!); setParameters({}); }} placeholder="Select an exact approved version" /></FormField>
            <FormField label="Governed Build system" description="Apply runtime, SDK, identity, budget and gates in Build first."><Select selectedOption={options.data?.systems.find(item => item.system_ref === systemRef) ? { label: systemRef, value: systemRef } : null}
              options={options.data?.systems.map(item => ({ label: item.label, value: item.system_ref })) ?? []} onChange={({ detail }) => setSystemRef(detail.selectedOption.value!)} placeholder="Select a system in this application" /></FormField>
            <FormField label="Project name"><Input value={projectName} onChange={({ detail }) => setProjectName(detail.value)} placeholder="application_agent" /></FormField>
            <FormField label="Optional framework adapter"><Select selectedOption={chosenAdapter ? { label: label(chosenAdapter.framework), value: chosenAdapter.adapter_ref } : null}
              options={options.data?.adapters.map(item => ({ label: `${label(item.framework)}${item.framework_version ? ` ${item.framework_version}` : ""}`, value: item.adapter_ref })) ?? []}
              onChange={({ detail }) => setAdapterRef(detail.selectedOption.value!)} /></FormField>
          </ColumnLayout>
          {setup.data && <div className="marketplace-binding-list" aria-label="Mandatory inherited Build boundaries">{["Identity", "Gateway", "Registry", "Policy", "Contracts", "FinOps", "Observability", "CI gates"].map(value => <Badge color="blue" key={value}>{value} required</Badge>)}</div>}
          {chosenAdapter && <ExpandableSection headerText="Adapter capability matrix"><SpaceBetween size="s"><Box>Supported: {chosenAdapter.supported_features.map(label).join(", ")}.</Box><Box>Unsupported: {chosenAdapter.unsupported_features.map(label).join(", ")}. Direct provider/tool calls require a separately conformed application implementation.</Box><Box>Dependencies: {chosenAdapter.required_packages.length ? chosenAdapter.required_packages.join(", ") : "Installed AIGP Runtime only"}.</Box></SpaceBetween></ExpandableSection>}
          {selected?.manifest.parameters.map(parameter => <FormField key={parameter.name} label={parameter.label} description={parameter.description}><Input value={parameters[parameter.name] ?? ""} onChange={({ detail }) => setParameters(current => ({ ...current, [parameter.name]: detail.value }))} placeholder={parameter.type === "boolean" ? "true or false" : parameter.type} /></FormField>)}
          <FormField label="Upgrade / rollback predecessor" description="Optional. It must identify a project in this same system. New generation and CI remain required."><Input value={previousGeneration} onChange={({ detail }) => setPreviousGeneration(detail.value)} placeholder="generation:..." /></FormField>
          {upgrade.data && <ExpandableSection headerText="Reviewed version difference" defaultExpanded><SpaceBetween size="s">
            <Box>Changed: {upgrade.data.changed_fields.map(label).join(", ") || "Version metadata only"}.</Box>
            <Box>Additional permissions: {upgrade.data.permission_additions.join(", ") || "None declared"}.</Box>
            <Box>Additional gates: {upgrade.data.gate_additions.join(", ") || "None declared"}. Egress: {upgrade.data.egress_additions.join(", ") || "None declared"}.</Box>
            <Box>No provider cost or state/codec migration estimate is asserted. Review the selected owner's compatibility and deployment evidence before promotion.</Box>
            <StatusIndicator type="info">New generation and CI required; running workloads remain unchanged.</StatusIndicator>
          </SpaceBetween></ExpandableSection>}
          <Button variant="primary" disabled={!canGenerate || !selected || !systemRef || !setup.data?.setup || Boolean(previousGeneration && (!upgrade.data || upgrade.error))} loading={mutation.isPending} onClick={() => run("generate")}>Generate editable project</Button>
          {!canGenerate && <Box>Generation requires scoped Build, generation and artifact-read permissions.</Box>}
          </SpaceBetween>
        </Container>
        <Container header={<Header variant="h2">Project lineage</Header>}>
          <Table items={projects.data?.items ?? []} loading={projects.isLoading} loadingText="Reading generated projects" trackBy="ref"
            columnDefinitions={[{ id: "name", header: "Project", cell: item => canDownload ? <Button variant="inline-link" onClick={() => setGenerationRef(item.ref)}>{item.project_name}</Button> : item.project_name },
              { id: "system", header: "System", cell: item => <Ref value={item.system_ref} /> }, { id: "source", header: "Source", cell: item => item.source_revision ?? "Awaiting reviewed source" },
              { id: "assets", header: "Asset versions", cell: item => item.asset_lock.map(lock => `${lock.asset_ref} ${lock.version}`).join(", ") }]}
            empty={<Box padding="m">No generated projects are recorded in this application environment.</Box>} />
          <SpaceBetween direction="horizontal" size="s"><Button disabled={!projectCursor} onClick={() => setProjectCursor("")}>First project page</Button><Button disabled={!projects.data?.next_cursor} onClick={() => setProjectCursor(projects.data!.next_cursor!)}>Next project page</Button></SpaceBetween>
        </Container>
        {project.data && <div className="marketplace-inspect-layout">
          <Container header={<Header variant="h2">Selected project</Header>}><SpaceBetween size="m"><Ref value={project.data.ref} /><Ref value={project.data.bundle.bundle_digest} />
            <Box>AIGP {project.data.spec.sdk_release} · {label(project.data.spec.adapter.framework)} · revision {project.data.revision}</Box>
            <ExpandableSection headerText="Template → project → source"><SpaceBetween size="s">{project.data.bundle.asset_lock.map(item => <div key={item.asset_ref}><Ref value={item.asset_ref} /><Box>Version {item.version}</Box><Ref value={item.manifest_digest} /><Ref value={item.artifact_digest} /></div>)}<Ref value={project.data.edited_digest} /><Ref value={project.data.source_revision} /><Ref value={project.data.previous_generation_ref} /></SpaceBetween></ExpandableSection>
            <FormField label="Checked-out source revision"><Input value={sourceRevision} onChange={({ detail }) => setSourceRevision(detail.value)} placeholder="Exact application commit" /></FormField>
            <FormField label="Source artifact digest" description="CI must independently verify the actual source and generated/edited file lock."><Input value={sourceDigest} onChange={({ detail }) => setSourceDigest(detail.value)} placeholder="sha256:..." /></FormField>
            <Button disabled={!canBind || Boolean(files)} loading={mutation.isPending} onClick={() => run("bind")}>Bind source for certification</Button>
            <Link to="/build?stage=certify">Run the existing CI and evaluation gates</Link><Link to="/build?stage=nominate">Nominate the certified candidate</Link><Link to="/execute">Operator reviews execution</Link>
          </SpaceBetween></Container>
          <Container header={<Header variant="h2" description="Source edits are drafts until Apply. Inherited controls, dependency pins and gate files stay protected.">Editable source</Header>}>
            <SpaceBetween size="m"><FormField label="Generated file"><Select selectedOption={currentFile ? { label: currentFile.path, value: currentFile.path } : null} options={currentFiles.map(file => ({ label: file.path, value: file.path }))}
              onChange={({ detail }) => setFilePath(detail.selectedOption.value!)} /></FormField>
              <FormField label={market.protectedFiles.has(filePath) ? "Inherited configuration (read only)" : "Application source draft"}><Textarea value={currentFile?.content ?? ""} rows={18} readOnly={!canGenerate || market.protectedFiles.has(filePath)}
                onChange={({ detail }) => setFiles(market.editableFiles(currentFiles, filePath, detail.value))} /></FormField>
              <SpaceBetween direction="horizontal" size="s"><Button variant="primary" disabled={!canGenerate || !files} loading={mutation.isPending} onClick={() => run("edit")}>Apply source edits</Button><Button disabled={!files} onClick={() => setFiles(undefined)}>Discard draft edits</Button>
                {canDownload && <Button disabled={Boolean(files)} onClick={() => { const row = project.data!; const blob = new Blob([JSON.stringify({ files: currentFiles, file_digests: row.edited_digest ? row.edited_file_digests : row.bundle.file_digests,
                  lineage: { generation_ref: row.ref, bundle_digest: row.bundle.bundle_digest, edited_digest: row.edited_digest } }, null, 2)], { type: "application/json" }), url = URL.createObjectURL(blob), anchor = document.createElement("a"); anchor.href = url; anchor.download = "aigp-project.json"; anchor.click(); URL.revokeObjectURL(url); }}>Download applied bundle</Button>}
              </SpaceBetween>
            </SpaceBetween>
          </Container>
        </div>}
      </SpaceBetween> },
      ...(canPublish || canReview ? [{ id: "review", label: "Publish and review", content: <SpaceBetween size="m">
        {canPublish && <Container header={<Header variant="h2" description="Generic examples start as publisher drafts. Bind real source, signature and provenance references; publication never approves reuse.">Publish immutable version</Header>}><SpaceBetween size="m">
          <SpaceBetween direction="horizontal" size="s">{options.data?.template_drafts.map(draft => <Button key={draft.manifest.asset_ref} onClick={() => setPublisherText(JSON.stringify(draft, null, 2))}>{draft.manifest.display_name} draft</Button>)}</SpaceBetween>
          {!options.data?.template_drafts.length && <Box>Apply a governed Build setup to load generic publisher drafts, or enter a complete version manifest from your publisher.</Box>}
          <FormField label="Asset manifest and exact template JSON" description="The current authenticated principal must be the publisher. Keep secret values out of metadata and source."><Textarea value={publisherText} rows={16} onChange={({ detail }) => setPublisherText(detail.value)} /></FormField>
          <Button variant="primary" disabled={!publisherText.trim()} loading={mutation.isPending} onClick={() => run("publish")}>Publish draft version</Button>
        </SpaceBetween></Container>}
        <Container header={<Header variant="h2">Selected version lifecycle</Header>}>{selected ? <SpaceBetween size="m"><AssetDetail asset={selected} />
          <FormField label="Review reason"><Input value={reason} onChange={({ detail }) => setReason(detail.value)} placeholder="Record the decision and evidence context" /></FormField>
          <SpaceBetween direction="horizontal" size="s">
            {canPublish && ["draft", "quarantined"].includes(selected.state) && selected.manifest.publisher_ref === options.data?.publishing_actor_ref && <Button loading={mutation.isPending} onClick={() => run("lifecycle", "submitted")}>Submit for independent review</Button>}
            {canReview && selected.manifest.publisher_ref !== options.data?.publishing_actor_ref && <>
              {["submitted", "approved", "deprecated"].includes(selected.state) && <Button variant="primary" disabled={!options.data?.verifier_configured} loading={mutation.isPending} onClick={() => run("lifecycle", "approved")}>{selected.state === "approved" ? "Refresh verification" : "Verify and approve reuse"}</Button>}
              {selected.state === "submitted" && <Button loading={mutation.isPending} onClick={() => run("lifecycle", "quarantined")}>Quarantine</Button>}
              {selected.state === "approved" && <Button loading={mutation.isPending} onClick={() => run("lifecycle", "deprecated")}>Deprecate</Button>}
              {["submitted", "quarantined", "approved", "deprecated"].includes(selected.state) && <Button loading={mutation.isPending} onClick={() => run("lifecycle", "revoked")}>Revoke new reuse</Button>}
            </>}
          </SpaceBetween>
          {!options.data?.verifier_configured && <Alert type="info">The platform owner must configure a trusted verification adapter before approving assets. Publisher claims alone cannot pass this review.</Alert>}
          <Box>Revocation blocks new generation and promotion. Running workloads keep their own drain, rollback and incident-response controls.</Box>
        </SpaceBetween> : <Box>Select a version in the catalogue to submit, review, deprecate or revoke it.</Box>}</Container>
      </SpaceBetween> }] : []),
    ]} />
  </SpaceBetween>;
}
