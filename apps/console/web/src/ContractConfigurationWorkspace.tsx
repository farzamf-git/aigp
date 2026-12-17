import { useEffect, useRef, useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Badge, Box, Button, Checkbox, ColumnLayout, Container, ExpandableSection, FormField, Header,
  Input, Multiselect, Select, SpaceBetween, Spinner, Table, Tabs, Textarea,
} from "@cloudscape-design/components";
import * as api from "./api";
import * as onboarding from "./onboardingApi";
import type * as Wire from "./contracts.generated";
import { ErrorMessage, Ref, Status, usePermission, useScope } from "./ui";
import { useSession } from "./session";
import { parseReviewedJson } from "./reviewedJson";
import { platformCatalog } from "./platformCatalog";
import {
  capabilityClosure, configurationIntentError, contractIntentError, definitionForSchemas,
  emptyConfiguration, emptyContract, ownerFieldRules, parseConfigurationIntent, parseContractIntent,
  sameAuthoringIntent, schemaParameters, type SchemaParameter,
} from "./contractConfigurationModel";
import "./ContractConfigurationWorkspace.css";

type Page<T> = { items: T[]; next_cursor: string | null };
const json = (value: unknown) => JSON.stringify(value, null, 2);
const label = (owner: string) => platformCatalog.find(item => item.name === owner)?.title ?? owner.replaceAll("_", " ");
type Command = {
  path: string; revision: number; payload: unknown; subject?: string; method?: "POST" | "PUT";
  isCurrent: () => boolean; accepted: (value: unknown) => void;
};

function Choice({ name, value, options, disabled, onChange, description }: {
  name: string; value: string; options: { value: string; label: string; description?: string }[];
  disabled: boolean; onChange: (value: string) => void; description?: string;
}) {
  const selected = options.find(item => item.value === value);
  return <FormField label={name} description={description}>
    <Select ariaLabel={name} selectedOption={selected ?? (value ? { value, label: `${value} · unavailable` } : null)}
      disabled={disabled || !options.length} options={options} placeholder={options.length ? `Select ${name.toLowerCase()}` : "No approved choices available"}
      filteringType="auto" onChange={({ detail }) => onChange(detail.selectedOption.value!)} />
  </FormField>;
}

function Parameter({ field, value, inherited, disabled, onChange, onInvalid }: {
  field: SchemaParameter; value: unknown; inherited: unknown; disabled: boolean;
  onChange: (value: unknown) => void; onInvalid: (error: string) => void;
}) {
  const [raw, setRaw] = useState<string>(), [error, setError] = useState("");
  const valueIdentity = JSON.stringify(value);
  useEffect(() => { setRaw(undefined); setError(""); onInvalid(""); }, [field.name, valueIdentity]); // keep invalid input local
  const display = value === undefined ? inherited : value;
  const description = `${field.description} ${value === undefined ? "Inherited; no application override." : "Application override."} ${field.required ? "Required by the owner model." : "Optional."}`;
  const invalid = (message: string) => { setError(message); onInvalid(message); };
  const commit = (next: unknown) => { invalid(""); onChange(next); };
  const control = field.enumValues.length && field.enumValues.every(item => typeof item === "string")
    ? <Select ariaLabel={field.label} disabled={disabled} selectedOption={display == null ? null : { value: String(display), label: String(display) }}
      options={field.enumValues.map(item => ({ value: String(item), label: String(item) }))} onChange={({ detail }) => commit(detail.selectedOption.value)} />
    : field.type === "boolean"
      ? <Checkbox checked={display === true} disabled={disabled} onChange={({ detail }) => commit(detail.checked)}>{field.label}</Checkbox>
      : ["string", "number", "integer"].includes(field.type)
        ? <Input ariaLabel={field.label} disabled={disabled} value={raw ?? (display == null ? "" : String(display))}
          type={field.type === "string" ? "text" : "number"} onChange={({ detail }) => {
            if (field.type === "string") { commit(detail.value); return; }
            setRaw(detail.value);
            if (!detail.value) { commit(undefined); return; }
            const next = Number(detail.value);
            if (!Number.isFinite(next) || (field.type === "integer" && !Number.isSafeInteger(next))) {
              invalid(`Enter ${field.type === "integer" ? "an exact integer" : "a finite number"}.`); return;
            }
            commit(next);
          }} />
        : <Textarea ariaLabel={field.label} rows={4} disabled={disabled}
          value={raw ?? (display === undefined ? "" : json(display))} placeholder="Leave omitted to inherit"
          onChange={({ detail }) => {
            setRaw(detail.value);
            if (!detail.value.trim()) { commit(undefined); return; }
            try { commit(parseReviewedJson(detail.value)); } catch (failure) { invalid(failure instanceof Error ? failure.message : "Use valid JSON."); }
          }} />;
  return <FormField label={field.type === "boolean" ? undefined : field.label} description={description} errorText={error}
    constraintText={disabled ? "Inherited owner control; no editable rule is published." : `Owner validates ${field.type} values when compiled.`}>
    <SpaceBetween size="xs">{control}{value !== undefined && !disabled && <Button onClick={() => { setRaw(undefined); commit(undefined); }}>Use inherited value</Button>}</SpaceBetween>
  </FormField>;
}

function ArtifactReview({ compilation, prefix, current }: { compilation: Wire.CompilationResult; prefix: string; current: () => boolean }) {
  const [selection, setSelection] = useState<Wire.CompilationArtifact | null>(null), [content, setContent] = useState("");
  const [error, setError] = useState<unknown>(), [loading, setLoading] = useState(false);
  const origin = useRef(0);
  useEffect(() => { origin.current++; setSelection(null); setContent(""); setError(undefined); return () => { origin.current++; }; }, [compilation.ref]);
  async function inspect(item: Wire.CompilationArtifact) {
    const epoch = ++origin.current;
    setSelection(item); setContent(""); setError(undefined); setLoading(true);
    try {
      const text = await api.compiledArtifact(`${prefix}/artifacts/${encodeURIComponent(item.artifact_ref)}`, item);
      if (current() && origin.current === epoch) setContent(text);
    } catch (failure) { if (current() && origin.current === epoch) setError(failure); }
    finally { if (current() && origin.current === epoch) setLoading(false); }
  }
  return <SpaceBetween size="m">
    <Table items={compilation.artifact_manifest} trackBy="filename" columnDefinitions={[
      { id: "file", header: "Generated artifact", cell: item => item.filename },
      { id: "size", header: "Bytes", cell: item => item.size_bytes },
      { id: "digest", header: "Immutable digest", cell: item => <Ref value={item.digest} /> },
      { id: "inspect", header: "Review", cell: item => <Button disabled={loading} onClick={() => { void inspect(item); }}>Inspect {item.filename}</Button> },
    ]} empty={<Box padding="m">No runnable artifact is emitted while compilation is blocked or outputs are unresolved.</Box>} />
    {selection && <Container header={<Header variant="h3">{selection.filename}</Header>}>
      <SpaceBetween size="s"><ErrorMessage error={error} />{loading && <Spinner />}
        {!!content && <><Badge color="green">Exact bytes verified</Badge><pre className="contract-config-json">{content}</pre>
          <Box color="text-body-secondary">Review only. Python is displayed as text; no generated code is executed here.</Box></>}
      </SpaceBetween>
    </Container>}
  </SpaceBetween>;
}

export function ContractConfigurationWorkspace() {
  const scope = useScope(), session = useSession(), queryClient = useQueryClient();
  const application = scope.applicationRef, environment = scope.environmentRef;
  const ready = Boolean(application && environment), prefix = ready ? onboarding.onboardingPrefix(application, environment) : "";
  const read = usePermission("onboarding:read"), contractsRead = usePermission("contracts:read"), configurationRead = usePermission("configuration:read");
  const contractsDraft = usePermission("contracts:draft") && usePermission("onboarding:draft");
  const configurationDraft = usePermission("configuration:draft") && usePermission("onboarding:draft");
  const validate = usePermission("contracts:draft") && usePermission("onboarding:validate");
  const compile = usePermission("configuration:compile") && usePermission("onboarding:validate");
  const [tab, setTab] = useState(configurationRead ? "configuration" : "contracts");
  const [sourceInventory, setSourceInventory] = useState(""), [source, setSource] = useState(""), [parents, setParents] = useState<string[]>([]);
  const [owner, setOwner] = useState(""), [notice, setNotice] = useState("");
  const [contract, setContract] = useState<Wire.ContractDraft | null>(null), [contractText, setContractText] = useState(json(emptyContract()));
  const [configuration, setConfiguration] = useState<Wire.ConfigurationDraft | null>(null), [configurationText, setConfigurationText] = useState("");
  const [validation, setValidation] = useState<Wire.ContractValidationRecord | null>(null), [compilation, setCompilation] = useState<Wire.CompilationResult | null>(null);
  const [invalidFields, setInvalidFields] = useState<Record<string, string>>({});
  const authority = `${scope.ref}|${[...scope.actions].sort().join(",")}`;
  const workspace = `${application}|${environment}|${authority}`;
  const mounted = useRef(true), epoch = useRef(0), origin = useRef(workspace), configurationEdited = useRef(false);
  origin.current = workspace;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; epoch.current++; }; }, []);
  useEffect(() => {
    configurationEdited.current = false;
    epoch.current++; setContract(null); setContractText(json(emptyContract())); setConfiguration(null); setConfigurationText("");
    setSourceInventory(""); setSource(""); setParents([]); setOwner(""); setNotice(""); setValidation(null); setCompilation(null); setInvalidFields({});
  }, [application, environment, authority]);
  const capture = () => {
    const allocated = workspace, revision = epoch.current;
    return () => mounted.current && origin.current === allocated && epoch.current === revision && session.isCurrentSession();
  };
  const choices = useQuery({ queryKey: ["configuration-authoring", application, environment],
    queryFn: () => api.api<Wire.ConfigurationAuthoringChoices>(`${prefix}/configuration/authoring-choices`), enabled: ready && read && configurationRead });
  const sources = useInfiniteQuery({ queryKey: ["approved-source-inventories", application, environment],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.api<Page<Wire.ApprovedSourceInventory>>(`${prefix}/source-model-inventories?limit=25${pageParam ? "&cursor=" + encodeURIComponent(pageParam) : ""}`),
    getNextPageParam: page => page.next_cursor, enabled: ready && read && contractsRead });
  const sourceRows = read && contractsRead ? sources.data?.pages.flatMap(page => page.items) ?? [] : [];
  const manifest = useQuery({ queryKey: ["approved-source-manifest", application, environment, sourceInventory],
    queryFn: () => api.api<Wire.ApplicationSchemaManifest>(`${prefix}/source-model-inventories/${encodeURIComponent(sourceInventory)}`),
    enabled: ready && read && contractsRead && Boolean(sourceInventory) });
  const approvedManifest = read && contractsRead ? manifest.data : undefined;
  const contractDrafts = useInfiniteQuery({ queryKey: ["contract-drafts", application, environment], initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.api<Page<Wire.ContractDraft>>(`${prefix}/contract-drafts?limit=25${pageParam ? "&cursor=" + encodeURIComponent(pageParam) : ""}`),
    getNextPageParam: page => page.next_cursor, enabled: ready && read && contractsRead });
  const configurationDrafts = useInfiniteQuery({ queryKey: ["configuration-drafts", application, environment], initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => api.api<Page<Wire.ConfigurationDraft>>(`${prefix}/configuration-drafts?limit=25${pageParam ? "&cursor=" + encodeURIComponent(pageParam) : ""}`),
    getNextPageParam: page => page.next_cursor, enabled: ready && read && configurationRead });
  const currentContract = useQuery({ queryKey: ["contract-draft", application, environment, contract?.ref],
    queryFn: () => api.api<Wire.ContractDraft>(`${prefix}/contract-drafts/${encodeURIComponent(contract!.ref)}`),
    enabled: ready && read && contractsRead && Boolean(contract), staleTime: 0 });
  const currentConfiguration = useQuery({ queryKey: ["configuration-draft", application, environment, configuration?.ref],
    queryFn: () => api.api<Wire.ConfigurationDraft>(`${prefix}/configuration-drafts/${encodeURIComponent(configuration!.ref)}`),
    enabled: ready && read && configurationRead && Boolean(configuration), staleTime: 0 });
  useEffect(() => { if (!configurationText && choices.data && !configurationEdited.current) setConfigurationText(json(emptyConfiguration(choices.data))); }, [choices.data, configurationText]);
  const refresh = () => {
    for (const key of ["configuration-authoring", "contract-drafts", "configuration-drafts", "contract-draft", "configuration-draft", "approved-source-inventories", "approved-source-manifest"])
      void queryClient.invalidateQueries({ queryKey: [key, application, environment] });
  };
  const action = useMutation({
    mutationFn: (request: Command) => {
      if (!request.isCurrent()) throw new Error("Your session or allocated workspace changed. Reload this draft.");
      return onboarding.command(request.path, request.revision, request.payload, request.subject, request.method);
    },
    onSuccess: (result, request) => { if (request.isCurrent()) { request.accepted(result); refresh(); } },
    onError: (_, request) => { if (request.isCurrent()) refresh(); },
  });
  const busy = action.isPending;
  let contractValues: Wire.ContractDraftValues | undefined, configurationValues: Wire.ConfigurationDraftValues | undefined;
  let contractParseError = "", configurationParseError = "";
  try { contractValues = parseContractIntent(contractText); } catch (failure) { contractParseError = failure instanceof Error ? failure.message : "Use valid contract JSON."; }
  try { configurationValues = parseConfigurationIntent(configurationText); } catch (failure) { configurationParseError = failure instanceof Error ? failure.message : "Use valid configuration JSON."; }
  const contractError = contractParseError || (contractValues ? contractIntentError(contractValues, approvedManifest, contract?.values) : "");
  const configurationError = configurationParseError || (configurationValues && choices.data ? configurationIntentError(configurationValues, choices.data, configuration?.values) : "Load the approved owner choices.");
  const contractDirty = Boolean(contractValues && contract && !sameAuthoringIntent(contractValues, contract.values));
  const configurationDirty = Boolean(configurationValues && configuration && !sameAuthoringIntent(configurationValues, configuration.values));
  const contractStale = Boolean(contract && currentContract.data && contract.revision !== currentContract.data.revision);
  const configurationStale = Boolean(configuration && currentConfiguration.data && configuration.revision !== currentConfiguration.data.revision);
  const selectedOwner = choices.data?.installed_owner_schemas.find(item => item.owner === owner);
  const selectedParent = choices.data?.parent_profiles.find(item => parents.includes(item.ref) && item.owner === owner && item.schema_ref === selectedOwner?.schema_ref);
  const inputSchema = approvedManifest?.schemas.find(item => item.schema_ref === contractValues?.input_schema_ref);
  const outputSchema = approvedManifest?.schemas.find(item => item.schema_ref === contractValues?.output_schema_ref);
  const validators = approvedManifest?.validators.filter(item => item.input_schema_ref === inputSchema?.schema_ref && item.output_schema_ref === outputSchema?.schema_ref) ?? [];
  const editContract = (next: Wire.ContractDraftValues) => { epoch.current++; setContractText(json(next)); setValidation(null); setNotice(""); action.reset(); };
  const editConfiguration = (next: Wire.ConfigurationDraftValues) => { configurationEdited.current = true; epoch.current++; setConfigurationText(json(next)); setCompilation(null); setNotice(""); action.reset(); };
  const chooseContract = (item: Wire.ContractDraft) => {
    epoch.current++; setContract(item); setContractText(json(item.values)); setValidation(null); setNotice(""); action.reset();
    setSourceInventory(sourceRows.find(source => source.schema_refs.includes(item.values.input_schema_ref) && source.schema_refs.includes(item.values.output_schema_ref))?.ref ?? "");
  };
  const chooseConfiguration = (item: Wire.ConfigurationDraft) => {
    configurationEdited.current = true;
    epoch.current++; setConfiguration(item); setConfigurationText(json(item.values)); setCompilation(null); setNotice(""); setInvalidFields({}); action.reset();
    setOwner(item.values.selected_capabilities[0] ?? "");
  };
  const inheritedUnavailable = !choices.data?.parent_profiles.length || !choices.data.rule_sets.length;
  const editable = configurationDraft && !busy && Boolean(configurationValues);
  if (!ready) return <Alert type="info">Select an allocated application and canonical environment to author contracts and configuration.</Alert>;
  if (!read || (!contractsRead && !configurationRead)) return <Alert type="info">Your role does not include contract or configuration reads in this application.</Alert>;
  const sourcePicker = <SpaceBetween size="m">
    {contractsRead && <Choice name="Approved application source inventory" value={sourceInventory} disabled={busy || manifest.isFetching}
      options={sourceRows.map(item => ({ value: item.ref, label: item.manifest_ref, description: `${item.source_subject_ref} · ${item.sdk_release_ref} · inventory ${item.inventory_revision}` }))}
      onChange={value => {
        epoch.current++; setSourceInventory(value); setValidation(null); setCompilation(null);
        action.reset();
        const row = sourceRows.find(item => item.ref === value);
        setSource(row && choices.data?.source_choices.some(choice => choice.ref === row.source_subject_ref) ? row.source_subject_ref : "");
      }} description="Only scoped inventories verified by the trusted source/model attestation provider appear here." />}
    {sources.hasNextPage && <Button disabled={busy} loading={sources.isFetchingNextPage} onClick={() => { void sources.fetchNextPage(); }}>Load more approved sources</Button>}
    {contractsRead && !sources.isLoading && !sourceRows.length && <Alert type="info">No approved application source inventory is available. Its exporter must submit a signed schema manifest before application contracts can be authored.</Alert>}
    {manifest.isFetching && <Spinner />}
    {approvedManifest && <div className="contract-config-source"><Badge color="blue">Approved source</Badge><Ref value={approvedManifest.source_subject_ref} /><Badge color="grey">SDK {approvedManifest.sdk_release_ref}</Badge>
      <ExpandableSection headerText="Source, packages and validator provenance"><pre className="contract-config-json">{json({
        source_binding: approvedManifest.source_binding, installed_package_digests: approvedManifest.installed_package_digests,
        required_gate_refs: approvedManifest.required_gate_refs, validators: approvedManifest.validators, owner_mappings: approvedManifest.owner_mappings,
      })}</pre></ExpandableSection></div>}
  </SpaceBetween>;
  return <SpaceBetween size="l">
    <ErrorMessage error={choices.error ?? sources.error ?? manifest.error ?? contractDrafts.error ?? configurationDrafts.error ?? currentContract.error ?? currentConfiguration.error ?? action.error} retry={refresh} />
    {!!notice && <Alert type="success">{notice}</Alert>}
    <div className="contract-config-flow" aria-label="Contract and configuration flow">{["Approved source", "Inherited controls", "Editable intent", "Exact compilation", "CI and nomination"].map((step, index) => <div key={step}><span>{index + 1}</span><strong>{step}</strong></div>)}</div>
    <Tabs activeTabId={tab} onChange={({ detail }) => setTab(detail.activeTabId)}
      i18nStrings={{ scrollLeftAriaLabel: "Show previous contract and configuration tabs", scrollRightAriaLabel: "Show next contract and configuration tabs" }} tabs={[
      ...(configurationRead ? [{ id: "configuration", label: "Configuration studio", content: <SpaceBetween size="l">
        <Container header={<Header variant="h2" actions={configurationDraft && <Button disabled={busy || !choices.data} onClick={() => {
          configurationEdited.current = true;
          epoch.current++; setConfiguration(null); setConfigurationText(json(emptyConfiguration(choices.data!))); setCompilation(null); setInvalidFields({}); setNotice(""); setParents([]); action.reset();
        }}>New configuration</Button>}>Saved configuration drafts</Header>}>
          <Table items={configurationDrafts.data?.pages.flatMap(page => page.items) ?? []} trackBy="ref" loading={configurationDrafts.isLoading} columnDefinitions={[
            { id: "ref", header: "Draft", cell: item => <Button disabled={busy} onClick={() => chooseConfiguration(item)}>{item.ref}</Button> },
            { id: "owners", header: "Capabilities", cell: item => <Badge color="blue">{item.values.selected_capabilities.length} owners</Badge> },
            { id: "version", header: "Revision", cell: item => item.revision },
            { id: "target", header: "Approved target", cell: item => <Ref value={item.values.target_binding_ref} /> },
          ]} empty={<Box padding="m">No configuration draft has been saved in this application.</Box>} />
          {configurationDrafts.hasNextPage && <Button loading={configurationDrafts.isFetchingNextPage} disabled={busy} onClick={() => { void configurationDrafts.fetchNextPage(); }}>Load more configuration drafts</Button>}
        </Container>
        <Container header={<Header variant="h2" description="Owner schemas and enterprise restrictions are inherited. Application overrides become draft intent; compilation resolves current provider bindings and invokes the actual application Settings validator.">Visual configuration</Header>}>
          <SpaceBetween size="m">
            {choices.isLoading && <Spinner />}
            {choices.data?.adapter_status === "application_adapter_unconfigured" && <Alert type="info" header="Application authoring adapter is unavailable">
              Installed SDK schemas remain inspectable. Required approved inputs: {choices.data.required_inputs.map(item => item.replaceAll("_", " ")).join(", ")}.
            </Alert>}
            {configurationStale && <Alert type="warning" action={<Button disabled={busy} onClick={() => chooseConfiguration(currentConfiguration.data!)}>Reload saved configuration</Button>}>The saved revision changed while you edited. Reload before saving or compiling.</Alert>}
            {sourcePicker}
            {choices.data && configurationValues && <>
              <ColumnLayout columns={2}>
                <FormField label="AIGP capabilities" description="Required capabilities and their dependencies remain selected. The server rechecks the installed composition graph.">
                  <Multiselect ariaLabel="Configuration AIGP capabilities" deselectAriaLabel={item => `Remove ${item.label ?? item.value} capability`} disabled={!editable}
                    selectedOptions={configurationValues.selected_capabilities.map(value => ({ value, label: label(value) }))}
                    options={choices.data.installed_owner_schemas.map(item => ({ value: item.owner, label: label(item.owner), description: `${item.distribution} ${item.version}` }))}
                    filteringType="auto" onChange={({ detail }) => {
                      const selected = capabilityClosure(detail.selectedOptions.map(item => item.value!), choices.data!.installed_owner_schemas.map(item => item.owner));
                      editConfiguration({ ...configurationValues!, selected_capabilities: selected,
                        owner_schema_refs: Object.fromEntries(selected.map(item => [item, choices.data!.installed_owner_schemas.find(schema => schema.owner === item)!.schema_ref])),
                        application_values: Object.fromEntries(Object.entries(configurationValues!.application_values).filter(([item]) => selected.includes(item))),
                      }); setInvalidFields({}); if (!selected.includes(owner)) setOwner("");
                    }} />
                </FormField>
                <Choice name="Approved deployment target" value={configurationValues.target_binding_ref} disabled={!editable}
                  options={choices.data.target_choices.map(item => ({ value: item.ref, label: item.label, description: `revision ${item.revision} · ${item.digest}` }))}
                  onChange={value => editConfiguration({ ...configurationValues!, target_binding_ref: value })} />
                <Choice name="Approved compilation source" value={source} disabled={busy}
                  options={choices.data.source_choices.map(item => ({ value: item.ref, label: item.label, description: `revision ${item.revision} · ${item.digest}` }))}
                  onChange={value => { epoch.current++; setSource(value); setCompilation(null); }} description="SDK/source provenance is resolved by the approved compiler; no free-form source or package override is accepted." />
                <FormField label="Inherited parent profiles" description="Select the published parent read set to be compiled. These controls are read-only.">
                  <Multiselect ariaLabel="Inherited parent profiles" deselectAriaLabel={item => `Remove ${item.label ?? item.value} parent profile`} disabled={busy} selectedOptions={parents.map(value => ({
                    value, label: choices.data!.parent_profiles.find(item => item.ref === value)?.label ?? `${value} · unavailable`,
                  }))} options={choices.data.parent_profiles.filter(item => configurationValues!.selected_capabilities.includes(item.owner)
                    && item.schema_ref === configurationValues!.owner_schema_refs[item.owner]).map(item => ({
                    value: item.ref, label: item.label, description: `${label(item.owner)} · revision ${item.revision} · ${item.digest}`,
                  }))} onChange={({ detail }) => { epoch.current++; setParents(detail.selectedOptions.map(item => item.value!)); setCompilation(null); setInvalidFields({}); }} />
                </FormField>
              </ColumnLayout>
              {inheritedUnavailable && <Alert type="info">Published owner rules or parent profiles are unavailable. Every field remains locked until its owner supplies the approved baseline and allowed operations.</Alert>}
            </>}
              <div className="contract-config-studio" key="configuration-studio">
                <div>{choices.data && configurationValues ? <SpaceBetween size="m">
                  <Choice name="Configure capability" value={owner} disabled={busy}
                    options={configurationValues.selected_capabilities.map(value => ({ value, label: label(value) }))} onChange={value => { setOwner(value); setInvalidFields({}); }} />
                  {selectedOwner && <SpaceBetween size="m"><div className="contract-config-source"><Badge color="blue">{label(owner)}</Badge><Badge color="grey">{selectedOwner.schema_name}</Badge><Ref value={selectedOwner.schema_ref} /></div>
                    <ExpandableSection headerText="Inherited configuration and owner rules"><SpaceBetween size="s">
                      {selectedParent ? <><Ref value={selectedParent.ref} /><Ref value={selectedParent.digest} /><pre className="contract-config-json">{json(selectedParent.values)}</pre></>
                        : <Box>No parent for this capability has been selected. Required inheritance is resolved and checked before compilation.</Box>}
                      <Table items={choices.data.rule_sets.filter(item => item.capability === owner).flatMap(item => item.rules)} columnDefinitions={[
                        { id: "pointer", header: "Field", cell: item => <Ref value={item.pointer} /> }, { id: "rule", header: "Allowed operation", cell: item => <Badge color={item.operation === "locked" ? "grey" : "blue"}>{item.operation.replaceAll("_", " ")}</Badge> },
                        { id: "effect", header: "Change effect", cell: item => item.effect.replaceAll("_", " ") },
                      ]} empty={<Box>No owner rules are published; fields remain locked.</Box>} />
                    </SpaceBetween></ExpandableSection>
                    <div className="contract-config-parameters">{schemaParameters(selectedOwner.schema_definition).map(field => {
                      const rules = ownerFieldRules(choices.data!, owner, field.name), writable = rules.length && rules.every(rule => !["locked", "owner_proof"].includes(rule.operation));
                      const fieldKey = `${owner}:${field.name}`;
                      return <Parameter key={fieldKey} field={field} value={configurationValues!.application_values[owner]?.[field.name]} inherited={selectedParent?.values[field.name]}
                        disabled={!editable || !writable || !selectedParent} onInvalid={message => setInvalidFields(previous => {
                          if (!message && !(fieldKey in previous)) return previous;
                          const next = { ...previous }; if (message) next[fieldKey] = message; else delete next[fieldKey]; return next;
                        })} onChange={value => {
                          const values = { ...configurationValues!.application_values[owner] };
                          if (value === undefined) delete values[field.name]; else Object.defineProperty(values, field.name, { value, enumerable: true, configurable: true, writable: true });
                          editConfiguration({ ...configurationValues!, application_values: { ...configurationValues!.application_values, [owner]: values } });
                        }} />;
                    })}</div>
                    <ExpandableSection headerText="Actual installed SDK schema"><pre className="contract-config-json">{json(selectedOwner.schema_definition)}</pre></ExpandableSection>
                  </SpaceBetween>}
                </SpaceBetween> : <Alert type="info">Correct the configuration JSON to restore its visual owner fields. Invalid editor text remains local.</Alert>}</div>
                <aside><SpaceBetween size="m">
                  <FormField label="Editable configuration draft" errorText={configurationError}><Textarea ariaLabel="Configuration draft JSON" rows={22} readOnly={!configurationDraft} disabled={busy}
                    value={configurationText} onChange={({ detail }) => { configurationEdited.current = true; epoch.current++; setConfigurationText(detail.value); setCompilation(null); setNotice(""); setInvalidFields({}); action.reset(); }} /></FormField>
                  {!!Object.keys(invalidFields).length && <Alert type="warning">Correct invalid visual field input before saving. Invalid text has not replaced the last valid JSON value.</Alert>}
                  {configurationDraft && <Button variant="primary" loading={busy} disabled={busy || !!configurationError || !!Object.keys(invalidFields).length || configurationStale}
                    onClick={() => action.mutate({ path: `${prefix}/configuration-drafts${configuration ? "/" + encodeURIComponent(configuration.ref) : ""}`,
                      revision: configuration?.revision ?? 0, subject: configuration?.ref, method: configuration ? "PUT" : "POST", payload: structuredClone(configurationValues),
                      isCurrent: capture(), accepted: result => { const saved = result as Wire.ConfigurationDraft; setConfiguration(saved); setConfigurationText(json(saved.values)); setCompilation(null); setNotice("Configuration draft saved. Provider resources and traffic have not changed."); },
                    })}>{configuration ? "Apply configuration draft changes" : "Save configuration draft"}</Button>}
                  <Box color="text-body-secondary">Contract, output-slot and secret-policy bindings already saved here remain inspectable. New bindings require an approved catalogue projection; this editor does not invent references.</Box>
                  {compile && <Button disabled={busy || !configuration || configurationDirty || configurationStale || !!configurationError || !!Object.keys(invalidFields).length
                    || !configurationValues || !choices.data?.source_choices.some(item => item.ref === source) || !parents.length
                    || parents.some(ref => !choices.data!.parent_profiles.some(item => item.ref === ref && configurationValues!.selected_capabilities.includes(item.owner)))}
                    onClick={() => action.mutate({ path: `${prefix}/configuration-drafts/${encodeURIComponent(configuration!.ref)}/compile`, revision: configuration!.revision,
                      subject: configuration!.ref, payload: { source_subject_ref: source, target_binding_ref: configurationValues!.target_binding_ref, parent_read_set_refs: parents } satisfies Wire.ConfigurationCompilePayload,
                      isCurrent: capture(), accepted: result => { setCompilation(result as Wire.CompilationResult); setNotice(""); },
                    })}>Compile saved configuration</Button>}
                  {configurationDirty && <Box color="text-body-secondary">Save these edits before compiling. Compilation always binds a persisted exact draft revision.</Box>}
                </SpaceBetween></aside>
              </div>
          </SpaceBetween>
        </Container>
        {compilation && <Container header={<Header variant="h2">Generated bundle and lineage</Header>}><SpaceBetween size="m">
          <Status value={compilation.status} /><Ref value={compilation.ref} /><Ref value={compilation.input_digest} />
          <Alert type={compilation.status === "ready_for_certification" ? "success" : "info"}>{compilation.status === "ready_for_certification"
            ? "Configuration and wiring artifacts are ready for source-bound CI certification. Nomination and approved deployment remain separate."
            : "Compilation cannot emit runnable application settings until its blockers and provider output slots are resolved."}</Alert>
          <Table items={compilation.blockers} columnDefinitions={[
            { id: "code", header: "Requirement", cell: item => item.code.replaceAll("_", " ") }, { id: "owner", header: "Owner", cell: item => item.owner ?? "Application adapter" },
            { id: "pointer", header: "Field or evidence", cell: item => item.pointer ?? item.requirement_ref ?? "See compiler inputs" },
          ]} empty={<Box>No compiler blocker is recorded.</Box>} />
          <ArtifactReview compilation={compilation} prefix={prefix} current={capture()} />
          <ExpandableSection headerText="Provenance, unresolved outputs and exact binding"><pre className="contract-config-json">{json(compilation)}</pre></ExpandableSection>
        </SpaceBetween></Container>}
      </SpaceBetween> }] : []),
      ...(contractsRead ? [{ id: "contracts", label: "Contract studio", content: <SpaceBetween size="l">
        <Container header={<Header variant="h2" actions={contractsDraft && <Button disabled={busy} onClick={() => { epoch.current++; setContract(null); setContractText(json(emptyContract())); setValidation(null); setNotice(""); action.reset(); }}>New contract</Button>}>Saved contract drafts</Header>}>
          <Table items={contractDrafts.data?.pages.flatMap(page => page.items) ?? []} trackBy="ref" loading={contractDrafts.isLoading} columnDefinitions={[
            { id: "contract", header: "Contract", cell: item => <Button disabled={busy} onClick={() => chooseContract(item)}>{item.values.contract_id}@{item.values.version}</Button> },
            { id: "family", header: "Boundary", cell: item => <Badge color="blue">{item.values.family.replaceAll("_", " ")}</Badge> },
            { id: "revision", header: "Draft revision", cell: item => item.revision },
          ]} empty={<Box padding="m">No contract draft has been saved in this application.</Box>} />
          {contractDrafts.hasNextPage && <Button loading={contractDrafts.isFetchingNextPage} disabled={busy} onClick={() => { void contractDrafts.fetchNextPage(); }}>Load more contract drafts</Button>}
        </Container>
        <Container header={<Header variant="h2" description="Choose actual approved application schemas and source-bound validators. Configuration schemas cannot become interface payloads.">Visual contract</Header>}>
          <SpaceBetween size="m">{sourcePicker}
            {contractStale && <Alert type="warning" action={<Button disabled={busy} onClick={() => chooseContract(currentContract.data!)}>Reload saved contract</Button>}>The saved contract revision changed. Reload before saving or validating.</Alert>}
            <div className="contract-config-studio" key="contract-studio"><div>{contractValues ? <SpaceBetween size="m">
              <Choice name="Contract boundary" value={contractValues.family} disabled={!contractsDraft || busy}
                options={[{ value: "interface", label: "API / MCP / tool interface" }, { value: "agent_handoff", label: "Agent handoff" }, { value: "phase_boundary", label: "Application phase boundary" }]}
                onChange={value => editContract({ ...emptyContract(value as Wire.ContractDraftValues["family"]), contract_id: contractValues!.contract_id, version: contractValues!.version })} />
              <ColumnLayout columns={2}><FormField label="Contract identifier"><Input ariaLabel="Contract identifier" value={contractValues.contract_id} disabled={!contractsDraft || busy}
                onChange={({ detail }) => editContract(definitionForSchemas({ ...contractValues!, contract_id: detail.value }, inputSchema, outputSchema))} /></FormField>
                <FormField label="Contract version"><Input ariaLabel="Contract version" value={contractValues.version} disabled={!contractsDraft || busy}
                  onChange={({ detail }) => editContract(definitionForSchemas({ ...contractValues!, version: detail.value }, inputSchema, outputSchema))} /></FormField></ColumnLayout>
              {contractValues.family === "interface" ? <>
                {["name", "semantic_operation", "summary", "description"].map(field => <FormField key={field} label={field.replaceAll("_", " ")}><Input ariaLabel={`Contract ${field.replaceAll("_", " ")}`}
                  value={typeof contractValues!.definition[field] === "string" ? String(contractValues!.definition[field]) : ""} disabled={!contractsDraft || busy}
                  onChange={({ detail }) => editContract({ ...contractValues!, definition: { ...contractValues!.definition, [field]: detail.value } })} /></FormField>)}
                <FormField label="Interface projections"><Multiselect ariaLabel="Interface projections" deselectAriaLabel={item => `Remove ${item.label ?? item.value} projection`} disabled={!contractsDraft || busy}
                  options={["api", "mcp_tool", "tool", "structured_output"].map(value => ({ value, label: value.replaceAll("_", " ") }))}
                  selectedOptions={(Array.isArray(contractValues.definition.kinds) ? contractValues.definition.kinds : []).map(value => ({ value: String(value), label: String(value).replaceAll("_", " ") }))}
                  onChange={({ detail }) => editContract({ ...contractValues!, definition: { ...contractValues!.definition, kinds: detail.selectedOptions.map(item => item.value) } })} /></FormField>
              </> : ["source", "target", "description"].map(field => <FormField key={field} label={`Handoff ${field}`} description={field === "description" ? undefined : "Application component name; actual source-bound boundary wiring must be proved by CI."}>
                <Input ariaLabel={`Handoff ${field}`} disabled={!contractsDraft || busy} value={String(contractValues!.definition[field] ?? "")}
                  onChange={({ detail }) => editContract({ ...contractValues!, definition: { ...contractValues!.definition, [field]: detail.value } })} />
              </FormField>)}
              <Choice name="Approved input schema" value={contractValues.input_schema_ref} disabled={!contractsDraft || busy}
                options={approvedManifest?.schemas.filter(item => item.schema_mode === "validation").map(item => ({ value: item.schema_ref, label: item.schema_name, description: item.schema_ref })) ?? []}
                onChange={value => {
                  const next = { ...contractValues!, input_schema_ref: value, validator_refs: [] };
                  editContract(definitionForSchemas(next, approvedManifest?.schemas.find(item => item.schema_ref === value), outputSchema));
                }} description="Validation mode from the approved application source." />
              <Choice name="Approved output schema" value={contractValues.output_schema_ref} disabled={!contractsDraft || busy}
                options={approvedManifest?.schemas.filter(item => item.schema_mode === "serialization").map(item => ({ value: item.schema_ref, label: item.schema_name, description: item.schema_ref })) ?? []}
                onChange={value => {
                  const next = { ...contractValues!, output_schema_ref: value, validator_refs: [] };
                  editContract(definitionForSchemas(next, inputSchema, approvedManifest?.schemas.find(item => item.schema_ref === value)));
                }} description="Serialization mode from the same approved application source." />
              <FormField label="Approved validators"><Multiselect ariaLabel="Approved validators" deselectAriaLabel={item => `Remove ${item.label ?? item.value} validator`} disabled={!contractsDraft || busy || !validators.length}
                selectedOptions={contractValues.validator_refs.map(value => ({ value, label: value }))}
                options={validators.map(item => ({ value: item.validator_ref, label: item.validator_ref, description: `${item.runtime_validation_mode} · ${item.validator_digest}` }))}
                onChange={({ detail }) => editContract({ ...contractValues!, validator_refs: detail.selectedOptions.map(item => item.value!) })} />
              </FormField>
              <FormField label="Source-bound consumers"><Multiselect ariaLabel="Source-bound consumers" deselectAriaLabel={item => `Remove ${item.label ?? item.value} consumer`} disabled={!contractsDraft || busy || !approvedManifest}
                selectedOptions={contractValues.consumer_refs.map(value => ({ value, label: value }))}
                options={[...new Set(approvedManifest?.owner_mappings.map(item => item.consumer_ref) ?? [])].map(value => ({ value, label: value }))}
                onChange={({ detail }) => editContract({ ...contractValues!, consumer_refs: detail.selectedOptions.map(item => item.value!) })} />
              </FormField>
              <ExpandableSection headerText="Input, output and consumer schema details"><pre className="contract-config-json">{json({ input: inputSchema, output: outputSchema, validators })}</pre></ExpandableSection>
            </SpaceBetween> : <Alert type="info">Correct the contract JSON to restore its visual boundary fields. Invalid editor text remains local.</Alert>}</div><aside><SpaceBetween size="m">
              <FormField label="Editable contract draft" errorText={contractError}><Textarea ariaLabel="Contract draft JSON" rows={26} readOnly={!contractsDraft} disabled={busy}
                value={contractText} onChange={({ detail }) => { epoch.current++; setContractText(detail.value); setValidation(null); setNotice(""); action.reset(); }} /></FormField>
              {contractsDraft && <Button variant="primary" disabled={busy || !!contractError || contractStale} loading={busy} onClick={() => action.mutate({
                path: `${prefix}/contract-drafts${contract ? "/" + encodeURIComponent(contract.ref) : ""}`, revision: contract?.revision ?? 0,
                subject: contract?.ref, method: contract ? "PUT" : "POST", payload: structuredClone(contractValues), isCurrent: capture(),
                accepted: result => { const saved = result as Wire.ContractDraft; setContract(saved); setContractText(json(saved.values)); setValidation(null); setNotice("Contract draft saved. Publication requires source-model CI and a reviewed plan."); },
              })}>{contract ? "Apply contract draft changes" : "Save contract draft"}</Button>}
              {validate && <Button disabled={busy || !contract || contractDirty || contractStale || !!contractError} onClick={() => action.mutate({
                path: `${prefix}/contract-drafts/${encodeURIComponent(contract!.ref)}/validate`, revision: contract!.revision, subject: contract!.ref,
                payload: { consumer_baseline_refs: contractValues!.baseline_refs } satisfies Wire.ContractValidationPayload, isCurrent: capture(),
                accepted: result => { setValidation(result as Wire.ContractValidationRecord); setNotice(""); },
              })}>Validate saved contract</Button>}
              <Box color="text-body-secondary">Validation never publishes or activates this contract. New compatibility baselines require an approved catalogue projection; saved baselines remain in the exact payload.</Box>
              {contractDirty && <Box color="text-body-secondary">Save these edits before validating the exact persisted revision.</Box>}
            </SpaceBetween></aside></div>
          </SpaceBetween>
        </Container>
        {validation && <Container header={<Header variant="h2">Schema validation and compatibility</Header>}><SpaceBetween size="m">
          <Badge color="green">Schema definition checked</Badge><Badge color="grey">Publication not approved</Badge><Ref value={validation.ref} />
          <Alert type="info">Source-model attestation, actual consumer CI and a reviewed publication plan remain required. No native provider acceptance is asserted.</Alert>
          <Table items={validation.compatibility} columnDefinitions={[
            { id: "direction", header: "Direction", cell: item => item.direction }, { id: "status", header: "Compatibility", cell: item => <Status value={item.status} /> },
            { id: "issues", header: "Findings", cell: item => item.issues.map(issue => <div key={`${issue.path}:${issue.reason_code}`}><Ref value={issue.path} /> {issue.reason_code}</div>) },
          ]} empty={<Box>No consumer baseline was selected; compatibility against existing consumers is not asserted.</Box>} />
          <ExpandableSection headerText="Exact validated revision, schema digests and lineage"><pre className="contract-config-json">{json(validation)}</pre></ExpandableSection>
        </SpaceBetween></Container>}
      </SpaceBetween> }] : []),
    ]} />
  </SpaceBetween>;
}
