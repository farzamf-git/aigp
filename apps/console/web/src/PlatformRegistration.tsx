import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Badge, Box, Button, Container, ExpandableSection, FormField, Header, Multiselect, SpaceBetween, Table, Textarea } from "@cloudscape-design/components";
import { api } from "./api";
import { command, onboardingPrefix } from "./onboardingApi";
import type { ApprovedRegistrationProfile, RegisteredService, RegistrationInput } from "./contracts.generated";
import { ErrorMessage, Ref, Status, usePermission, useScope } from "./ui";
import { parseReviewedObject } from "./reviewedJson";

export function registrationSelection(text: string, approvedRefs: string[]) {
  const value = parseReviewedObject(text);
  if (Object.keys(value).some(key => key !== "service_refs") || !Array.isArray(value.service_refs)
    || !value.service_refs.length || value.service_refs.length > 32 || value.service_refs.some(ref => typeof ref !== "string" || !approvedRefs.includes(ref))
    || new Set(value.service_refs).size !== value.service_refs.length) {
    throw new Error("Select 1–32 unique service references from this application's approved profile.");
  }
  return { service_refs: value.service_refs as string[] };
}

export function PlatformRegistration({ onPrepared }: { onPrepared: (intent: string) => void }) {
  const scope = useScope(), prefix = onboardingPrefix(scope.applicationRef, scope.environmentRef);
  const canRead = usePermission("registry:read"), canPlan = usePermission("onboarding:plan"), canRegister = usePermission("registry:register");
  const [services, setServices] = useState<string[]>([]), [raw, setRaw] = useState<string | null>(null), [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState<RegistrationInput | null>(null);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const profile = useQuery({
    queryKey: ["onboarding-registration-profile", scope.applicationRef, scope.environmentRef],
    queryFn: () => api<ApprovedRegistrationProfile>(`${prefix}/registration-profile`),
    enabled: canRead && expanded,
  });
  const registered = useQuery({
    queryKey: ["onboarding-registered-services", scope.applicationRef, scope.environmentRef],
    queryFn: () => api<{ items: RegisteredService[]; next_cursor: string | null }>(`${prefix}/registered-services`),
    enabled: canRead && expanded && Boolean(profile.data),
    refetchInterval: expanded ? 15_000 : false,
  });
  const text = raw ?? JSON.stringify({ service_refs: services }, null, 2);
  let selection: { service_refs: string[] } | null = null, validation = "";
  try { selection = registrationSelection(text, profile.data?.services.map(item => item.service_ref) ?? []); }
  catch (error) { validation = error instanceof Error ? error.message : "Select approved services."; }
  const prepare = useMutation({
    mutationFn: (value: { service_refs: string[] }) => command<RegistrationInput>(`${prefix}/registration-inputs`, 0, value),
    onSuccess: result => { if (mounted.current) setInput(result); },
  });
  if (!canRead) return null;
  return <ExpandableSection headerText="Approved shared service registration" expanded={expanded} onChange={({ detail }) => setExpanded(detail.expanded)}>
    <SpaceBetween size="l"><ErrorMessage error={profile.error ?? registered.error ?? prepare.error} retry={() => { void profile.refetch(); }} />
      <Alert type="info">This step registers exact application entries in the platform catalogue. It does not provision a runtime, grant identity access, enforce a budget or verify ordinary traffic. Admission stays quarantined until those independent gates pass.</Alert>
      {profile.data && <Container header={<Header variant="h2" description="Select only services approved for this exact application and environment. The reviewed bundle becomes input to a guarded plan.">Shared service choices</Header>}>
        <SpaceBetween size="m"><div className="enterprise-evidence-strip"><Badge color="blue">Platform-approved profile</Badge><Ref value={profile.data.allocation_policy.policy_ref} />
          <Ref value={profile.data.source_revision} /><Ref value={profile.data.sdk_release_ref} /></div>
          <FormField label="Approved services"><Multiselect ariaLabel="Approved shared services" disabled={!canPlan || !canRegister || prepare.isPending || raw !== null}
            selectedOptions={services.map(value => ({ value, label: profile.data!.services.find(item => item.service_ref === value)?.display_name ?? value }))}
            options={profile.data.services.map(item => ({ value: item.service_ref, label: item.display_name, description: `${item.owner} · ${item.provider ?? "provider-neutral"}` }))}
            onChange={({ detail }) => { setServices(detail.selectedOptions.map(item => item.value!)); setInput(null); }} filteringType="auto" /></FormField>
          <Table trackBy="service_ref" items={profile.data.services.filter(item => selection?.service_refs.includes(item.service_ref))} wrapLines
            empty={<Box padding="m">Select approved shared services to inspect their policy and configuration bindings.</Box>}
            columnDefinitions={[
              { id: "service", header: "Shared service", minWidth: 170, cell: item => <><strong>{item.display_name}</strong><small className="operations-subtext">{item.owner}</small></> },
              { id: "provider", header: "Approved provider binding", minWidth: 180, cell: item => item.provider_binding_ref ? <Ref value={item.provider_binding_ref} /> : "No provider binding recorded" },
              { id: "policy", header: "Policy / exact configuration", minWidth: 260, cell: item => <><Ref value={item.policy_ref} /><Ref value={item.configuration_digest} /></> },
            ]} />
          <ExpandableSection headerText="Review editable registration input"><SpaceBetween size="m"><FormField label="Reviewed registration input" errorText={raw !== null ? validation : undefined}>
            <Textarea ariaLabel="Reviewed registration input" rows={6} value={text} readOnly={!canPlan || !canRegister} disabled={prepare.isPending}
              onChange={({ detail }) => { setRaw(detail.value); setInput(null); }} />
          </FormField>{raw !== null && <Button disabled={prepare.isPending} onClick={() => { setRaw(null); setInput(null); }}>Return to selected services</Button>}</SpaceBetween></ExpandableSection>
          {canPlan && canRegister ? <Button variant="primary" loading={prepare.isPending} disabled={!selection || prepare.isPending} onClick={() => prepare.mutate(selection!)}>Prepare registration bundle</Button>
            : <Box>Your grants allow inspection. Preparing the bundle requires onboarding plan and registry registration authority.</Box>}
          {input && <SpaceBetween size="m"><Alert type="success">Registration input is saved with its exact configuration digest. Review and approval are still required.</Alert><Ref value={input.ref} /><Ref value={input.configuration_digest} />
            <Button onClick={() => onPrepared(JSON.stringify({ purpose: "bootstrap", subject: input.subject, allow_removals: false, allow_replacements: false }, null, 2))}>Review guarded registration plan</Button>
          </SpaceBetween>}
        </SpaceBetween>
      </Container>}
      {registered.data && <Container header={<Header variant="h2" counter={`(${registered.data.items.length})`} description="These are catalogue entries verified by independent read-back. They do not establish a running runtime.">Registered shared service entries</Header>}>
        <Table items={registered.data.items} trackBy="ref" wrapLines ariaLabels={{ tableLabel: "Registered shared service entries" }} empty={<Box padding="m">No shared service entry has completed registration in this workspace.</Box>} columnDefinitions={[
          { id: "service", header: "Service", minWidth: 170, cell: item => item.service.display_name },
          { id: "state", header: "Catalogue state", minWidth: 135, cell: item => <Status value={item.status} /> },
          { id: "operation", header: "Operation lineage", minWidth: 200, cell: item => <Ref value={item.operation_ref} /> },
          { id: "digest", header: "Exact content", minWidth: 230, cell: item => <Ref value={item.content_digest} /> },
        ]} />
        {registered.data.next_cursor && <Box>Additional entries are available through the scoped API. This page is a bounded inventory, not a total.</Box>}
      </Container>}
    </SpaceBetween>
  </ExpandableSection>;
}
