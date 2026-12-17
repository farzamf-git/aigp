import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Box, Button, ColumnLayout, Container, ExpandableSection, FormField, Header, Input, Multiselect, Select, SpaceBetween, Table, Tabs, Textarea } from "@cloudscape-design/components";
import { api } from "./api";
import * as onboarding from "./onboardingApi";
import { ErrorMessage, Ref, Status, useNow, usePermission, useScope } from "./ui";
import { platformCatalog } from "./platformCatalog";
import { parseReviewedObject } from "./reviewedJson";
import { ContractConfigurationWorkspace } from "./ContractConfigurationWorkspace";
import { PlatformRegistration } from "./PlatformRegistration";
import { CoordinationReviewSelector } from "./CoordinationReviewSelector";
import { coordinationReviewAvailability, onboardingPlanRequest } from "./coordinationPlanModel";
import "./OnboardingWorkspace.css";

type Page<T> = { items: T[]; next_cursor: string | null };
type Snapshot = onboarding.RecordHeader & { snapshot_digest: string };
type SchemaInventory = { schemas: { schema_ref: string; owner: string; schema_digest: string; schema_definition: unknown }[] };
export const parseReviewedPayload = parseReviewedObject;

function Allocation() {
  const queryClient = useQueryClient();
  const policies = useQuery({ queryKey: ["onboarding-policies"], queryFn: onboarding.allocationPolicies });
  const [policyRef, setPolicyRef] = useState(""), [name, setName] = useState(""), [useCase, setUseCase] = useState("");
  const [owner, setOwner] = useState(""), [repository, setRepository] = useState(""), [classification, setClassification] = useState("");
  const [created, setCreated] = useState<onboarding.Registration | null>(null);
  const policy = policies.data?.items.find(item => item.policy_ref === policyRef);
  useEffect(() => { setOwner(""); setRepository(""); setClassification(""); setCreated(null); }, [policyRef]);
  const allocate = useMutation({
    mutationFn: () => {
      if (!policy || !name.trim() || !useCase.trim() || !owner || !repository || !classification) throw new Error("Complete the approved allocation fields.");
      return onboarding.command<onboarding.Registration>("/v1/onboarding/applications", 0, {
        organisation_ref: policy.organisation_ref, display_name: name.trim(), use_case_ref: useCase.trim(),
        owner_ref: owner, source_repository_ref: repository, security_domain_ref: policy.security_domain_ref,
        data_classification_ref: classification, environment_refs: [policy.environment], allocation_policy_refs: [policy.policy_ref],
      });
    },
    onSuccess: result => { setCreated(result); void queryClient.invalidateQueries({ queryKey: ["scopes"] }); },
  });
  const choose = (label: string, value: string, values: string[], set: (next: string) => void) => <FormField label={label}>
    <Select ariaLabel={label} disabled={allocate.isPending} selectedOption={value ? { label: value, value } : null}
      options={values.map(item => ({ label: item, value: item }))} onChange={({ detail }) => set(detail.selectedOption.value!)} placeholder={`Select ${label.toLowerCase()}`} />
  </FormField>;
  return <SpaceBetween size="l"><Container header={<Header variant="h2" description="Platform administrators publish the available choices. Allocation creates a quarantined application; it does not enable traffic.">Allocate a use case</Header>}>
    <SpaceBetween size="m"><ErrorMessage error={policies.error ?? allocate.error} retry={() => { void policies.refetch(); }} />
      {choose("Allocation policy", policyRef, policies.data?.items.map(item => item.policy_ref) ?? [], setPolicyRef)}
      {!policies.isLoading && !policies.data?.items.length && <Alert type="info">No allocation policies are assigned to your organization. Ask a platform administrator to configure an approved policy.</Alert>}
      {policy && <ColumnLayout columns={2}><SpaceBetween size="m">
        <FormField label="Application name"><Input ariaLabel="Application name" value={name} disabled={allocate.isPending} onChange={({ detail }) => setName(detail.value)} /></FormField>
        <FormField label="Use case reference" description="The application's registered business use case reference."><Input ariaLabel="Use case reference" value={useCase} disabled={allocate.isPending} onChange={({ detail }) => setUseCase(detail.value)} /></FormField>
        {choose("Owner", owner, policy.permitted_owner_refs, setOwner)}
        {choose("Source repository", repository, policy.permitted_repository_refs, setRepository)}
        {choose("Data classification", classification, policy.permitted_data_classification_refs, setClassification)}
      </SpaceBetween><SpaceBetween size="m"><Badge color="blue">Inherited platform controls</Badge>
        <Box variant="awsui-key-label">Environment</Box><Ref value={policy.environment} />
        <Box variant="awsui-key-label">Security domain</Box><Ref value={policy.security_domain_ref} />
        <Box variant="awsui-key-label">Enterprise baseline · version {policy.platform_baseline_version}</Box><Ref value={policy.platform_baseline_ref} />
        <Ref value={policy.platform_baseline_digest} />
        <Box variant="awsui-key-label">Policy provenance</Box><Ref value={policy.source_policy_ref} />
      </SpaceBetween></ColumnLayout>}
      <Button variant="primary" loading={allocate.isPending} disabled={!policy || !name.trim() || !useCase.trim() || !owner || !repository || !classification} onClick={() => allocate.mutate()}>Allocate application</Button>
      {created && <Alert type="success">Allocated {created.display_name}: <Ref value={created.application_ref} />. A platform administrator must assign application access before its workspace appears in your selector. Admission remains quarantined.</Alert>}
    </SpaceBetween></Container></SpaceBetween>;
}

function ApplicationLifecycle() {
  const scope = useScope(), queryClient = useQueryClient();
  const now = useNow();
  const application = scope.applicationRef, environment = scope.environmentRef;
  const ready = Boolean(application && environment);
  const prefix = ready ? onboarding.onboardingPrefix(application, environment) : "";
  const binding = useQuery({ queryKey: ["onboarding-binding", application, environment], queryFn: () => onboarding.binding(application, environment), enabled: ready });
  const reviewScope = { ref: binding.data?.binding.scope_ref ?? "", applicationRef: application, environmentRef: environment };
  const drafts = useQuery({ queryKey: ["onboarding-drafts", application, environment], queryFn: () => api<Page<onboarding.Draft>>(`${prefix}/drafts`), enabled: ready });
  const [selectedDraft, setSelectedDraft] = useState<onboarding.Draft | null>(null);
  const [source, setSource] = useState(""), [manifest, setManifest] = useState(""), [sdk, setSdk] = useState("");
  const [capabilities, setCapabilities] = useState<string[]>([]), [configs, setConfigs] = useState(""), [services, setServices] = useState("");
  const [partner, setPartner] = useState<onboarding.DraftValues["partner_mode"]>("not_applicable");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null), [planView, setPlanView] = useState<onboarding.PlanView | null>(null);
  const [operationRef, setOperationRef] = useState(""), [reason, setReason] = useState("");
  const [planJson, setPlanJson] = useState(""), [purpose, setPurpose] = useState("registration");
  const [sourceAttestation, setSourceAttestation] = useState("");
  const [reviewReference, setReviewReference] = useState("");
  const [coordinationReview, setCoordinationReview] = useState<onboarding.CoordinationReview | null>(null);
  const [stage, setStage] = useState("compose");
  const mounted = useRef(true), draftOrigin = useRef<string | null>(null), planOrigin = useRef<string | null>(null);
  const scopeOrigin = useRef("");
  scopeOrigin.current = JSON.stringify([scope.ref, application, environment, [...scope.actions].sort()]);
  draftOrigin.current = selectedDraft?.ref ?? null;
  planOrigin.current = planView?.plan.ref ?? null;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const canDraft = usePermission("onboarding:draft"), canValidate = usePermission("onboarding:validate"),
    canPlan = usePermission("onboarding:plan"), canApprove = usePermission("onboarding:approve"),
    canApply = usePermission("onboarding:apply"), canReconcile = usePermission("onboarding:reconcile");
  const canContracts = usePermission("contracts:read");
  const schemaInventory = useQuery({ queryKey: ["onboarding-schemas", application, environment], queryFn: () => api<SchemaInventory>(`${prefix}/schema-inventory`), enabled: ready && canContracts });
  const operation = useQuery({
    queryKey: ["onboarding-operation", application, environment, operationRef],
    queryFn: () => onboarding.operation(application, environment, operationRef),
    enabled: ready && Boolean(operationRef),
    refetchInterval: query => query.state.data && ["queued", "running", "waiting_provider"].includes(query.state.data.operation.state) ? 3000 : false,
  });
  useEffect(() => {
    setSelectedDraft(null); setSnapshot(null); setPlanView(null); setOperationRef("");
    setSource(""); setManifest(""); setSdk(""); setCapabilities([]); setConfigs(""); setServices(""); setReason(""); setSourceAttestation(""); setPlanJson("");
    setReviewReference(""); setCoordinationReview(null);
  }, [application, environment, scope.ref]);
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["onboarding-binding", application, environment] });
    void queryClient.invalidateQueries({ queryKey: ["onboarding-drafts", application, environment] });
  };
  const values: onboarding.DraftValues = {
    source_revision: source.trim(), sdk_release_ref: sdk.trim(), system_manifest_ref: manifest.trim(),
    selected_capability_ids: capabilities, owner_configuration_draft_refs: configs.split("\n").map(value => value.trim()).filter(Boolean),
    requested_service_refs: services.split("\n").map(value => value.trim()).filter(Boolean), partner_mode: partner,
  };
  const save = useMutation({
    mutationFn: () => onboarding.command<onboarding.Draft>(`${prefix}/drafts${selectedDraft ? "/" + encodeURIComponent(selectedDraft.ref) : ""}`, selectedDraft?.revision ?? 0, values, selectedDraft?.ref, selectedDraft ? "PATCH" : "POST"),
    onSuccess: value => { setSelectedDraft(value); setSnapshot(null); setPlanView(null); refresh(); },
  });
  const validate = useMutation({
    mutationFn: () => {
      if (!selectedDraft) throw new Error("Save the draft first.");
      return onboarding.command<Snapshot>(`${prefix}/drafts/${encodeURIComponent(selectedDraft.ref)}/validate`, selectedDraft.revision,
        sourceAttestation.trim() ? { source_attestation_ref: sourceAttestation.trim() } : {}, selectedDraft.ref);
    },
    onSuccess: result => {
      const draftRef = selectedDraft!.ref;
      if (!mounted.current || draftOrigin.current !== draftRef) return;
      setSnapshot(result); refresh();
      void api<onboarding.Draft>(`${prefix}/drafts/${encodeURIComponent(draftRef)}`).then(value => {
        if (mounted.current && draftOrigin.current === draftRef) setSelectedDraft(value);
      }).catch(() => { refresh(); });
    },
  });
  const prepare = useMutation({
    mutationFn: async () => {
      const origin = scopeOrigin.current;
      const request = onboardingPlanRequest(application, environment, planJson,
        purpose === "activation" ? reviewReference : "", coordinationReview, reviewScope, Date.now());
      return { origin, value: await onboarding.command<onboarding.PlanView>(request.path, 0, request.payload) };
    },
    onSuccess: ({ origin, value }) => { if (mounted.current && scopeOrigin.current === origin) setPlanView(value); },
  });
  const approve = useMutation({
    mutationFn: () => {
      if (!planView) throw new Error("Prepare a plan first.");
      return onboarding.command(`${prefix}/plans/${encodeURIComponent(planView.plan.ref)}/approval`, planView.status_revision,
        { plan_digest: planView.plan.plan_digest, decision: "approve", reason_code: reason.trim() }, planView.status.ref);
    },
    onSuccess: () => {
      if (planView) {
        const ref = planView.plan.ref;
        void onboarding.plan(application, environment, ref).then(value => {
          if (mounted.current && planOrigin.current === ref) setPlanView(value);
        }).catch(() => { refresh(); });
      }
    },
  });
  const apply = useMutation({
    mutationFn: () => {
      if (!planView?.status.approval_ref) throw new Error("Approval of this exact plan is required.");
      return onboarding.command<onboarding.OperationView["operation"]>(`${prefix}/plans/${encodeURIComponent(planView.plan.ref)}/apply`, planView.status_revision,
        { plan_digest: planView.plan.plan_digest, approval_ref: planView.status.approval_ref }, planView.status.ref);
    },
    onSuccess: value => { setOperationRef(value.ref); refresh(); },
  });
  const reconcile = useMutation({
    mutationFn: () => onboarding.command(`${prefix}/operations/${encodeURIComponent(operationRef)}/reconcile`, operation.data!.status_revision, { mode: "read_back_only" }, operationRef),
    onSuccess: () => { void operation.refetch(); },
  });
  useEffect(() => {
    if (!snapshot || !["registration", "activation"].includes(purpose)) return;
    setPlanJson(JSON.stringify({ purpose, subject: { kind: "effective-binding-snapshot", snapshot_ref: snapshot.ref, snapshot_digest: snapshot.snapshot_digest }, allow_removals: false, allow_replacements: false }, null, 2));
  }, [snapshot, purpose]);
  const selectDraft = (draft: onboarding.Draft) => {
    setSelectedDraft(draft); setSource(draft.values.source_revision); setManifest(draft.values.system_manifest_ref); setSdk(draft.values.sdk_release_ref);
    setCapabilities(draft.values.selected_capability_ids); setConfigs(draft.values.owner_configuration_draft_refs.join("\n"));
    setServices(draft.values.requested_service_refs.join("\n")); setPartner(draft.values.partner_mode); setSnapshot(null); setPlanView(null);
  };
  if (!ready) return <Alert type="info">Select an allocated application and environment to configure its onboarding.</Alert>;
  const busy = save.isPending || validate.isPending || prepare.isPending || approve.isPending || apply.isPending || reconcile.isPending;
  return <SpaceBetween size="l"><ErrorMessage error={binding.error ?? drafts.error ?? schemaInventory.error ?? save.error ?? validate.error ?? prepare.error ?? approve.error ?? apply.error ?? reconcile.error} retry={refresh} />
    {binding.data && <Container header={<Header variant="h2">Admission and inherited controls</Header>}><ColumnLayout columns={3}>
      <SpaceBetween size="s"><Status value={binding.data.admission.state} /><Ref value={binding.data.admission.ref} /><Box>Ordinary traffic {binding.data.ordinary_traffic_verified ? "independently verified" : "not verified"}</Box></SpaceBetween>
      <SpaceBetween size="s"><Box variant="awsui-key-label">Platform baseline · version {binding.data.binding.platform_baseline_version}</Box><Ref value={binding.data.binding.platform_baseline_ref} /><Ref value={binding.data.binding.platform_baseline_digest} /></SpaceBetween>
      <SpaceBetween size="s"><Box variant="awsui-key-label">Application baseline</Box><Ref value={binding.data.binding.application_baseline_ref} /><Ref value={binding.data.binding.application_baseline_digest} /></SpaceBetween>
    </ColumnLayout><ExpandableSection headerText={`Shared allocations (${binding.data.binding.service_allocations.length})`}><Table items={binding.data.binding.service_allocations} trackBy="allocation_ref" columnDefinitions={[
      { id: "service", header: "Service", cell: item => <Ref value={item.service_ref} /> }, { id: "owner", header: "Owner", cell: item => item.owner_ref },
      { id: "state", header: "Binding", cell: item => <Status value={item.state} /> }, { id: "provider", header: "Verified provider binding", cell: item => item.provider_binding_ref ? <Ref value={item.provider_binding_ref} /> : "Awaiting verification" },
    ]} empty={<Box padding="m">No shared service has been allocated yet.</Box>} /></ExpandableSection></Container>}
    {binding.data && <PlatformRegistration onPrepared={intent => { setPurpose("bootstrap"); setPlanJson(intent); setPlanView(null); setReviewReference(""); setCoordinationReview(null); setStage("plan"); }} />}
    <Tabs activeTabId={stage} onChange={({ detail }) => setStage(detail.activeTabId)} i18nStrings={{ scrollLeftAriaLabel: "Scroll onboarding stages left", scrollRightAriaLabel: "Scroll onboarding stages right" }} tabs={[
      { id: "compose", label: "1 · Compose", content: <SpaceBetween size="l">
        <Container header={<Header variant="h2" description="Every selected capability uses its installed AIGP owner schema. Builders retain the inherited enterprise baseline.">Application configuration</Header>}>
          <SpaceBetween size="m"><Select ariaLabel="Saved onboarding draft" disabled={busy} selectedOption={selectedDraft ? { label: selectedDraft.ref, value: selectedDraft.ref } : null}
            options={drafts.data?.items.map(item => ({ label: item.ref, value: item.ref, description: `${item.draft_state} · revision ${item.revision}` })) ?? []}
            placeholder="Create a draft or select a saved draft" onChange={({ detail }) => selectDraft(drafts.data!.items.find(item => item.ref === detail.selectedOption.value)!)} />
            <ColumnLayout columns={2}><SpaceBetween size="m">
              <FormField label="Source revision"><Input ariaLabel="Source revision" value={source} readOnly={!canDraft} disabled={busy} onChange={({ detail }) => setSource(detail.value)} /></FormField>
              <FormField label="SDK release" description="Required: the verified AIGP release referenced by the application's signed source."><Input ariaLabel="SDK release" value={sdk} readOnly={!canDraft} disabled={busy} onChange={({ detail }) => setSdk(detail.value)} /></FormField>
              <FormField label="System manifest reference"><Input ariaLabel="System manifest reference" value={manifest} readOnly={!canDraft} disabled={busy} onChange={({ detail }) => setManifest(detail.value)} /></FormField>
              <FormField label="AIGP capabilities"><Multiselect ariaLabel="AIGP capabilities" disabled={!canDraft || busy} selectedOptions={capabilities.map(value => ({ value, label: platformCatalog.find(item => item.name === value)?.title ?? value }))}
                options={platformCatalog.map(item => ({ value: item.name, label: item.title, description: item.summary }))}
                onChange={({ detail }) => setCapabilities(detail.selectedOptions.map(item => item.value!))} filteringType="auto" /></FormField>
              <FormField label="Partner mode"><Select ariaLabel="Partner mode" disabled={!canDraft || busy} selectedOption={{ label: partner.replaceAll("_", " "), value: partner }} options={["not_applicable", "controlled", "approved_real"].map(value => ({ label: value.replaceAll("_", " "), value }))} onChange={({ detail }) => setPartner(detail.selectedOption.value as onboarding.DraftValues["partner_mode"])} /></FormField>
            </SpaceBetween><SpaceBetween size="m">
              <FormField label="Owner configuration draft references" description="One approved, scoped draft reference per line."><Textarea ariaLabel="Owner configuration draft references" value={configs} readOnly={!canDraft} disabled={busy} onChange={({ detail }) => setConfigs(detail.value)} /></FormField>
              <FormField label="Requested shared services" description="One platform service reference per line. Plans resolve actual allocations before configuration is compiled."><Textarea ariaLabel="Requested shared services" value={services} readOnly={!canDraft} disabled={busy} onChange={({ detail }) => setServices(detail.value)} /></FormField>
              <ExpandableSection headerText="Generated draft payload"><pre className="onboarding-json">{JSON.stringify(values, null, 2)}</pre></ExpandableSection>
            </SpaceBetween></ColumnLayout>
            {canDraft && <Button variant="primary" loading={save.isPending} disabled={busy || !source.trim() || !sdk.trim() || !manifest.trim() || !capabilities.length} onClick={() => save.mutate()}>{selectedDraft ? "Apply draft changes" : "Save draft"}</Button>}
          </SpaceBetween></Container>
        {canContracts && <Container header={<Header variant="h2" description="Source-derived schemas include declared fields, validation constraints, and required inputs.">Contracts and configuration schemas</Header>}>
          <SpaceBetween size="s">{schemaInventory.data?.schemas.map(item => <ExpandableSection key={item.schema_ref} headerText={item.schema_ref}><SpaceBetween size="s">
            <Ref value={item.schema_digest} /><pre className="onboarding-json">{JSON.stringify(item.schema_definition, null, 2)}</pre>
          </SpaceBetween></ExpandableSection>)}</SpaceBetween>
        </Container>}
      </SpaceBetween> },
      { id: "validate", label: "2 · Validate", content: <Container header={<Header variant="h2" description="The compiler binds the exact source, configuration, contracts, parents, and verified service outputs into an immutable snapshot.">Validate the saved draft</Header>}>
        <SpaceBetween size="m">{selectedDraft ? <><Ref value={selectedDraft.ref} /><Status value={selectedDraft.draft_state} /><Box>Revision {selectedDraft.revision}</Box></> : <Alert type="info">Save or select a draft in Compose first.</Alert>}
          <FormField label="Source attestation reference" description="The application's approved CI signs this evidence. An empty value is accepted only when its trusted compiler can resolve the required attestation."><Input ariaLabel="Source attestation reference" value={sourceAttestation} disabled={busy || !canValidate} onChange={({ detail }) => setSourceAttestation(detail.value)} /></FormField>
          {canValidate && <Button variant="primary" disabled={!selectedDraft || busy} loading={validate.isPending} onClick={() => validate.mutate()}>Compile and validate</Button>}
          {snapshot && <Alert type="success">Immutable snapshot created: <Ref value={snapshot.ref} /><Ref value={snapshot.snapshot_digest} />. This is configuration validation; native certification and activation remain separate gates.</Alert>}
        </SpaceBetween></Container> },
      { id: "plan", label: "3 · Review and apply", content: <SpaceBetween size="l"><Container header={<Header variant="h2" description="An approved adapter computes the effects. The reviewed digest, current grants, read set, and provider fences must all remain valid.">Prepare a guarded plan</Header>}>
        <SpaceBetween size="m"><Select ariaLabel="Onboarding plan purpose" disabled={busy} selectedOption={{ value: purpose, label: purpose.replaceAll("_", " ") }} options={["registration", "activation", "bootstrap", "contract_publication", "retirement", "compensation"].map(value => ({ value, label: value.replaceAll("_", " ") }))} onChange={({ detail }) => { setPurpose(detail.selectedOption.value!); setPlanView(null); setPlanJson(""); setReviewReference(""); setCoordinationReview(null); }} />
          {purpose === "activation" && <CoordinationReviewSelector key={scopeOrigin.current} scope={reviewScope} reference={reviewReference}
            disabled={busy || !binding.data || Boolean(binding.error)} onReferenceChange={reference => { setReviewReference(reference); setPlanView(null); }}
            onReviewChange={setCoordinationReview} />}
          <FormField label="Reviewed subject and plan intent" description="Registration and activation populate from the validated snapshot. Other purposes require their approved artifact bundle and typed subject. No resource deletion or replacement is approved by default.">
            <Textarea ariaLabel="Reviewed plan payload" rows={12} value={planJson} readOnly={!canPlan} disabled={busy} onChange={({ detail }) => { setPlanJson(detail.value); setPlanView(null); }} />
          </FormField>
          {canPlan && <Button variant="primary" loading={prepare.isPending}
            disabled={!planJson.trim() || busy || (purpose === "activation" && Boolean(reviewReference)
              && (Boolean(binding.error) || coordinationReviewAvailability(coordinationReview, reviewReference, reviewScope, now) !== "current"))}
            onClick={() => prepare.mutate()}>Prepare read-only plan</Button>}
        </SpaceBetween></Container>
        {planView && <Container header={<Header variant="h2" actions={<Button disabled={busy} onClick={() => {
          const ref = planView.plan.ref;
          void onboarding.plan(application, environment, ref).then(value => {
            if (mounted.current && planOrigin.current === ref) setPlanView(value);
          }).catch(() => { refresh(); });
        }}>Refresh eligibility</Button>}>Exact plan</Header>}>
          <SpaceBetween size="m"><Status value={planView.eligibility} /><Ref value={planView.plan.ref} /><Ref value={planView.plan.plan_digest} />
            <Table items={planView.plan.effects} trackBy="effect_id" columnDefinitions={[
              { id: "owner", header: "Owner", cell: item => item.owner }, { id: "action", header: "Effect", cell: item => item.action },
              { id: "target", header: "Target binding", cell: item => <Ref value={item.target_binding_ref} /> },
            ]} empty={<Box padding="m">This plan contains no provider effects.</Box>} />
            {canApprove && planView.status.state === "ready" && <><FormField label="Approval reason code"><Input ariaLabel="Approval reason code" value={reason} disabled={busy} onChange={({ detail }) => setReason(detail.value)} /></FormField>
              <Button loading={approve.isPending} disabled={!/^[A-Za-z0-9_.:-]+$/.test(reason) || busy} onClick={() => approve.mutate()}>Approve exact digest</Button></>}
            {canApply && <Button variant="primary" loading={apply.isPending} disabled={busy || planView.eligibility !== "approved" || !planView.status.approval_ref} onClick={() => apply.mutate()}>Apply approved plan</Button>}
            <ExpandableSection headerText="Plan, status and lineage"><pre className="onboarding-json">{JSON.stringify(planView, null, 2)}</pre></ExpandableSection>
          </SpaceBetween></Container>}
      </SpaceBetween> },
      { id: "operations", label: "4 · Operations", content: <Container header={<Header variant="h2" description="Unknown provider outcomes require read-back reconciliation. The Console does not retry uncertain writes or restore unrelated resources.">Track execution</Header>}>
        <SpaceBetween size="m"><FormField label="Operation reference"><Input ariaLabel="Onboarding operation reference" value={operationRef} disabled={busy} onChange={({ detail }) => setOperationRef(detail.value)} /></FormField>
          <ErrorMessage error={operation.error} retry={() => { void operation.refetch(); }} />
          {operation.data && <><Status value={operation.data.operation.state} /><Ref value={operation.data.operation.plan_ref} /><Ref value={operation.data.operation.plan_digest} />
            <Table items={operation.data.effects} trackBy="ref" columnDefinitions={[
              { id: "effect", header: "Effect", cell: item => item.effect_id }, { id: "state", header: "State", cell: item => <Status value={item.state} /> },
              { id: "verification", header: "Verification", cell: item => item.verification_refs.map(ref => <Ref key={ref} value={ref} />) },
            ]} empty={<Box padding="m">No effect has been dispatched.</Box>} />
            {canReconcile && operation.data.operation.state === "reconciliation_required" && <Button loading={reconcile.isPending} onClick={() => reconcile.mutate()}>Reconcile through read-back</Button>}
            <ExpandableSection headerText="Execution lineage"><pre className="onboarding-json">{JSON.stringify(operation.data, null, 2)}</pre></ExpandableSection>
          </>}
        </SpaceBetween></Container> },
    ]} />
  </SpaceBetween>;
}
export function OnboardingWorkspace({ canAllocate }: { canAllocate: boolean }) {
  const canRead = usePermission("onboarding:read");
  const canContracts = usePermission("contracts:read"), canConfiguration = usePermission("configuration:read");
  return <SpaceBetween size="l"><Header variant="h1" description="Onboard a use case into the enterprise platform, inherit controls, bind shared services, and activate only verified releases.">Application onboarding</Header>
    <ol className="onboarding-stages" aria-label="Onboarding lifecycle">{["Allocate", "Bootstrap", "Contracts", "Configure", "Certify", "Activate", "Monitor"].map((label, index) => <li key={label}><span>{index + 1}</span>{label}</li>)}</ol>
    <Tabs i18nStrings={{ scrollLeftAriaLabel: "Scroll onboarding workspaces left", scrollRightAriaLabel: "Scroll onboarding workspaces right" }} tabs={[
      ...(canRead ? [{ id: "application", label: "Selected application", content: <ApplicationLifecycle /> }] : []),
      ...(canRead && (canContracts || canConfiguration) ? [{ id: "contract-config", label: "Contracts and configuration", content: <ContractConfigurationWorkspace /> }] : []),
      ...(canAllocate ? [{ id: "allocate", label: "Allocate application", content: <Allocation /> }] : []),
    ]} />
  </SpaceBetween>;
}
