// Builder › Onboard a build (plan WP BLD-3, gaps 11, 12, 25, 60, 64): one stepper from a new use case
// (or MCP server) to its first governed call, ending in Builder › My use cases. Every step calls an
// existing route; the Console runs no effects and creates no CodeConnections resource. Layout follows the
// Console prototype (docs/platform-planes.html): eight Build steps, then Try the agent. Memory and Package read the
// approved hook-up (#830); no Console route writes a strategy (the kit owns them), packages, signs or makes keys.
import { useState, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert, Box, Button, Container, FormField, Header, Input, KeyValuePairs, RadioGroup, Select, SpaceBetween, StatusIndicator, Table, Tabs, Textarea,
} from "@cloudscape-design/components";
import * as api from "./api";
import * as onboarding from "./onboardingApi";
import { effectiveSpoke, spoke as spokeRecord } from "./controllerApi";
import type * as Wire from "./contracts.generated";
import { ErrorMessage, Ref, Status, usePermission, useScope } from "./ui";
import { parseReviewedObject } from "./reviewedJson";
import {
  buildKinds, createProblem, gateRows, hookupRequest, iamModeLabel, iamResults, keyRows, kitEnvelopeProblem, kitKind, memoryRows,
  myUseCasesHref, repositoryLinkProblem, repositoryRef, ruleLabel, ruleResults, ruleRows, steps, type BuildKind, type StepId,
} from "./onboardBuildModel";
import "./OnboardBuild.css";

const strategyTypes: Wire.MemoryStrategyType[] = ["SEMANTIC", "SUMMARIZATION", "USER_PREFERENCE", "EPISODIC"];
const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;
const viewOnly = <span className="onboard-tag">view only</span>;
// Each step's panel title (the prototype's box heading); read-only steps carry the view-only tag.
const panels: Record<StepId, { title: string; readOnly?: boolean }> = {
  create: { title: "What you build" }, repository: { title: "Repository" }, rules: { title: "How the rules inherit", readOnly: true },
  memory: { title: "Memory rules", readOnly: true }, review: { title: "Agent review" }, proofs: { title: "Proofs Control asks for" },
  package: { title: "Package and keys", readOnly: true }, submit: { title: "Submit" }, try: { title: "Try the agent" },
};
function RuleStatus({ result }: { result: Wire.RuleResult }) {
  if (result.status === "met") return <StatusIndicator type="success">met</StatusIndicator>;
  if (result.status === "missing") return <StatusIndicator type={result.blocking ? "error" : "warning"}>{result.blocking ? "missing · blocks" : "missing · report only"}</StatusIndicator>;
  return <StatusIndicator type="pending">unknown</StatusIndicator>;
}
const resultColumns = [
  { id: "rule", header: "Rule", cell: (item: Wire.RuleResult) => ruleLabel(item.rule_id) },
  { id: "source", header: "From", cell: (item: Wire.RuleResult) => item.source },
  { id: "status", header: "State", cell: (item: Wire.RuleResult) => <RuleStatus result={item} /> },
  { id: "reason", header: "Reason", cell: (item: Wire.RuleResult) => item.reason || "none" },
];

// The Onboard a build stepper.
export function OnboardBuild() {
  const scope = useScope();
  const [step, setStep] = useState<StepId>("create");
  const [kind, setKind] = useState<BuildKind>("use-case");
  const [policyRef, setPolicyRef] = useState(""), [name, setName] = useState(""), [useCaseRef, setUseCaseRef] = useState("");
  const [link, setLink] = useState({ connectionArn: "", repository: "", branch: "main" });
  const [spokeId, setSpokeId] = useState(""), [systemRef, setSystemRef] = useState("");
  const [envelope, setEnvelope] = useState(""), [inputs, setInputs] = useState("{}"), [stage, setStage] = useState("dev");
  const [prompt, setPrompt] = useState("");
  const [candidateRef, setCandidateRef] = useState(""), [reviewAgent, setReviewAgent] = useState<"build_review" | "iam_review" | "">("");
  const [uses, setUses] = useState('{"model_ids": [], "tool_ids": [], "mcp_server_ids": []}'), [iamReport, setIamReport] = useState("");
  const canAllocate = usePermission("onboarding:allocate"), canRules = usePermission("control:read");
  const canTest = usePermission("build:test"), canSubmit = usePermission("execute:prepare");
  const policies = useQuery({ queryKey: ["onboarding-policies"], queryFn: onboarding.allocationPolicies, enabled: canAllocate });
  const policy = policies.data?.items.find(item => item.policy_ref === policyRef);
  const systems = useQuery({ queryKey: ["systems"], queryFn: api.systems, enabled: canTest });
  const rules = useQuery({ queryKey: ["spoke-effective", spokeId], queryFn: () => effectiveSpoke(spokeId.trim()), enabled: false });
  const spokeScope = useQuery({ queryKey: ["spoke", spokeId], queryFn: () => spokeRecord(spokeId.trim()), enabled: false });
  const canReview = usePermission("build:read"), canEdit = usePermission("build:edit");
  const linkProblem = repositoryLinkProblem(link);
  const register = useMutation({
    mutationFn: () => {
      const problem = createProblem({ name, useCaseRef }, Boolean(policy)) ?? linkProblem;
      if (problem || !policy) throw new Error(problem ?? "Choose the spoke allocation policy.");
      return onboarding.command<onboarding.Registration>("/v1/onboarding/applications", 0, {
        organisation_ref: policy.organisation_ref, display_name: name.trim(), use_case_ref: useCaseRef.trim(),
        owner_ref: policy.permitted_owner_refs[0], source_repository_ref: policy.permitted_repository_refs[0],
        security_domain_ref: policy.security_domain_ref, data_classification_ref: policy.permitted_data_classification_refs[0],
        environment_refs: [policy.environment], allocation_policy_refs: [policy.policy_ref],
      });
    },
  });
  const applicationRef = register.data?.application_ref ?? scope.applicationRef;
  const candidates = useQuery({ queryKey: ["build-candidates", applicationRef], queryFn: () => api.candidates(applicationRef || undefined), enabled: canReview });
  const review = useMutation({
    mutationFn: () => {
      if (!spokeScope.data) throw new Error("Load the hub and spoke rules in step 3 first.");
      const declared = parseReviewedObject(uses) as Wire.CatalogUses;
      const report = iamReport.trim() ? parseReviewedObject(iamReport) as Wire.IamAnalysisReport : null;
      return api.buildReview({ candidate_ref: candidateRef, hub_scope_ref: spokeScope.data.hub_scope_ref, spoke_scope_ref: spokeScope.data.scope_ref,
        uses: declared, iam_report: report, agent: reviewAgent || null, persona: "build" });
    },
  });
  const effective = rules.data;
  const needRules = <Alert type="info" action={<Button onClick={() => setStep("rules")}>Go to step 3</Button>}>Load the hub and spoke rules in step 3 first. This step reads them from the effective bundle.</Alert>;
  const composition = useMutation({ mutationFn: () => api.testSystem(systemRef) });
  const submit = useMutation({
    mutationFn: () => {
      const problem = kitEnvelopeProblem(envelope);
      if (problem) throw new Error(problem);
      const parsed = parseReviewedObject(inputs);
      return api.submitKit({ ...hookupRequest(applicationRef, useCaseRef.trim(), stage, 1, envelope), inputs: parsed });
    },
  });
  const hookup = useQuery({ queryKey: ["hookup", submit.data?.hookup_ref], queryFn: () => api.hookupStatus(submit.data!.hookup_ref),
    enabled: Boolean(submit.data), refetchInterval: query => query.state.data?.status === "RUNNING" ? 5000 : false });
  // Steps 4 and 7 read the approved hook-up of this use case and stage (Build package and Memory routes).
  const packageView = useQuery({ queryKey: ["build-package", useCaseRef, stage], queryFn: () => api.buildPackage(useCaseRef.trim(), stage.trim()),
    enabled: false });
  const memoryView = useQuery({ queryKey: ["build-memory", useCaseRef, stage], queryFn: () => api.buildMemory(useCaseRef.trim(), stage.trim()),
    enabled: false });
  const [strategy, setStrategy] = useState({ type: "SEMANTIC" as Wire.MemoryStrategyType, name: "", namespace: "", days: "" });
  const draft = useMutation({
    mutationFn: () => api.draftMemoryStrategy(useCaseRef.trim(), stage.trim(), {
      type: strategy.type, name: strategy.name.trim(), namespaces: [strategy.namespace.trim()],
      record_expiry_days: strategy.days.trim() ? Number(strategy.days) : null }),
  });
  const attempt = useMutation({ mutationFn: () => api.tryAgent({ application_ref: applicationRef, use_case_ref: useCaseRef.trim(), prompt: prompt.trim(), fault: null }) });
  const next = (id: StepId) => <Button onClick={() => setStep(id)}>Next: {steps.find(item => item.id === id)!.title}</Button>;
  const policyChoice = <FormField label="Spoke allocation policy" description="Your platform administrator publishes the spokes you may create in.">
    <Select ariaLabel="Spoke allocation policy" selectedOption={policyRef ? { label: policyRef, value: policyRef } : null} placeholder="Select a policy"
      options={(policies.data?.items ?? []).map(item => ({ label: item.policy_ref, value: item.policy_ref }))} onChange={({ detail }) => setPolicyRef(detail.selectedOption.value!)} />
  </FormField>;

  const content: Record<StepId, ReactNode> = {
    create: <SpaceBetween size="m">
      <FormField label="Kind" description="An MCP server goes through the same steps as a use case.">
        <RadioGroup ariaLabel="Kind" value={kind} onChange={({ detail }) => setKind(detail.value as BuildKind)} items={buildKinds} />
      </FormField>
      {!canAllocate && <Alert type="info">Creating a use case needs the onboarding allocation grant. Ask your platform administrator.</Alert>}
      {policyChoice}
      <FormField label="Application name"><Input ariaLabel="Application name" value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
      <FormField label="Use case reference"><Input ariaLabel="Use case reference" value={useCaseRef} onChange={({ detail }) => setUseCaseRef(detail.value)} /></FormField>
      <Box color="text-body-secondary">Kit kind: <Ref value={JSON.stringify(kitKind(kind))} /></Box>
      {next("repository")}
    </SpaceBetween>,
    repository: <SpaceBetween size="m">
      <Box color="text-body-secondary">AIGP writes no use-case code. Link the repository your CI builds; AIGP keeps the reference only.</Box>
      <FormField label="CodeConnections connection ARN"><Input ariaLabel="CodeConnections connection ARN" value={link.connectionArn} onChange={({ detail }) => setLink({ ...link, connectionArn: detail.value })} /></FormField>
      <FormField label="Repository (owner/name)"><Input ariaLabel="Repository" value={link.repository} onChange={({ detail }) => setLink({ ...link, repository: detail.value })} /></FormField>
      <FormField label="Branch"><Input ariaLabel="Branch" value={link.branch} onChange={({ detail }) => setLink({ ...link, branch: detail.value })} /></FormField>
      {linkProblem ? <Alert type="info">{linkProblem}</Alert> : <Box>Repository link: <Ref value={repositoryRef(link)} /></Box>}
      <ErrorMessage error={policies.error ?? register.error} />
      <Button variant="primary" loading={register.isPending} disabled={!canAllocate || Boolean(createProblem({ name, useCaseRef }, Boolean(policy)) ?? linkProblem)}
        onClick={() => register.mutate()}>Create the use case</Button>
      {register.data && <Alert type="success">Created {register.data.display_name}: <Ref value={register.data.application_ref} />. It inherits the hub and spoke bundles.</Alert>}
      {next("rules")}
    </SpaceBetween>,
    rules: <SpaceBetween size="m">
      <FormField label="Spoke"><Input ariaLabel="Spoke" value={spokeId} onChange={({ detail }) => setSpokeId(detail.value)} /></FormField>
      <Button disabled={!canRules || !spokeId.trim()} loading={rules.isFetching || spokeScope.isFetching} onClick={() => { void rules.refetch(); void spokeScope.refetch(); }}>Show the rules</Button>
      {!canRules && <Alert type="info">Reading the rules needs the Control read grant.</Alert>}
      <ErrorMessage error={rules.error ?? spokeScope.error} />
      {effective && <SpaceBetween size="m">
        <div className="onboard-inherit" role="list" aria-label="How the rules inherit">
          <div role="listitem" className="onboard-inherit-node hub"><b>Hub · universal</b><Ref value={effective.hub_ref} /></div>
          <span className="onboard-inherit-arrow" aria-hidden="true">→ inherits</span>
          <div role="listitem" className="onboard-inherit-node spoke"><b>Spoke</b><Ref value={effective.spoke_ref} /><Box variant="small">expands the hub, never contradicts it</Box></div>
          <span className="onboard-inherit-arrow" aria-hidden="true">→ inherits</span>
          <div role="listitem" className="onboard-inherit-node usecase"><b>Effective</b><Box variant="small">{count(effective.models.length, "model")} · {count(effective.tools.length, "tool")} · {count(effective.mcp_servers.length, "MCP server")}</Box></div>
        </div>
        <Table variant="embedded" ariaLabels={{ tableLabel: "Hub and spoke rules" }} items={ruleRows(effective)} columnDefinitions={[
          { id: "name", header: "Rule", cell: item => item.name },
          { id: "origin", header: "From", cell: item => item.origin },
          { id: "detail", header: "Value", cell: item => <Ref value={item.detail} /> },
        ]} />
      </SpaceBetween>}
      {next("memory")}
    </SpaceBetween>,
    memory: <SpaceBetween size="m">
      {!effective ? needRules : <SpaceBetween size="l">
        <Table variant="embedded" ariaLabels={{ tableLabel: "Memory rules" }}
          items={memoryRows(effective.bundle.memory_rules)} columnDefinitions={[
            { id: "memory", header: "Memory", cell: item => item.memory },
            { id: "strategy", header: "Strategy", cell: item => item.strategy },
            { id: "source", header: "Source", cell: () => <span className="onboard-tag locked">locked · Control</span> },
          ]} />
        <KeyValuePairs columns={3} items={[
          { label: "Namespace keys", value: effective.bundle.memory_rules.namespace_keys.map(item => item.key).join(", ") || "none set" },
          { label: "Encryption key", value: <Ref value={effective.bundle.memory_rules.encryption_key_arn ?? "none set"} /> },
          { label: "Strategies allowed", value: `${effective.bundle.memory_rules.strategies.length} of ${effective.bundle.memory_rules.max_strategies}` },
        ]} />
        <Box variant="small" color="text-body-secondary">From the effective bundle. You cannot remove or weaken the Controller&apos;s strategies.</Box>
      </SpaceBetween>}
      <Header variant="h3" description="The approved hook-up's Memory, read with GetMemory. Use case and stage come from steps 1 and 8.">Current strategies</Header>
      <Button disabled={!canReview || !useCaseRef.trim()} loading={memoryView.isFetching} onClick={() => memoryView.refetch()}>Load current strategies</Button>
      {memoryView.error && <ErrorMessage error={memoryView.error} />}
      {memoryView.data && <Table variant="embedded" ariaLabels={{ tableLabel: "Current strategies" }} items={memoryView.data.strategies}
        header={<Box>Memory <Ref value={memoryView.data.memory_id} />: <Status value={memoryView.data.status} /></Box>}
        empty="No strategies on this Memory." columnDefinitions={[
          { id: "name", header: "Name", cell: item => item.name },
          { id: "type", header: "Type", cell: item => item.type },
          { id: "status", header: "Status", cell: item => item.status ?? "unknown" },
          { id: "namespaces", header: "Namespaces", cell: item => item.namespaces.join(", ") },
        ]} />}
      <Header variant="h3" description="Strategies live in your kit's Memory resource. The Console drafts the change and checks it with the hook-up gate; you commit it, and the next hook-up applies it.">Add strategy</Header>
      <SpaceBetween size="s" direction="horizontal">
        <FormField label="Type"><Select ariaLabel="Strategy type" selectedOption={{ label: strategy.type, value: strategy.type }}
          options={strategyTypes.map(value => ({ label: value, value }))}
          onChange={({ detail }) => setStrategy({ ...strategy, type: detail.selectedOption.value as Wire.MemoryStrategyType })} /></FormField>
        <FormField label="Name"><Input ariaLabel="Strategy name" value={strategy.name} onChange={({ detail }) => setStrategy({ ...strategy, name: detail.value })} /></FormField>
        <FormField label="Namespace"><Input ariaLabel="Strategy namespace" placeholder="/facts/{actorId}" value={strategy.namespace}
          onChange={({ detail }) => setStrategy({ ...strategy, namespace: detail.value })} /></FormField>
        <FormField label="Record expiry (days)"><Input ariaLabel="Record expiry days" inputMode="numeric" value={strategy.days}
          onChange={({ detail }) => setStrategy({ ...strategy, days: detail.value })} /></FormField>
      </SpaceBetween>
      <Button disabled={!canEdit || !useCaseRef.trim() || !strategy.name.trim() || !strategy.namespace.trim()} loading={draft.isPending}
        onClick={() => draft.mutate()}>Draft kit change</Button>
      {draft.error && <ErrorMessage error={draft.error} />}
      {draft.data && <SpaceBetween size="s">
        <Box>Hook-up gate on the changed kit: <RuleStatus result={draft.data.check} /> {draft.data.check.reason}</Box>
        <Box variant="small">Replace <code>MemoryStrategies</code> of the <code>{draft.data.resource}</code> resource in your kit with:</Box>
        <Textarea ariaLabel="Kit change" readOnly rows={8} value={JSON.stringify(draft.data.memory_strategies, null, 2)} />
      </SpaceBetween>}
      {next("review")}
    </SpaceBetween>,
    review: <SpaceBetween size="m">
      {!spokeScope.data && needRules}
      <FormField label="Candidate" description="A candidate your CI certified; the review reads it against the hub and spoke catalogs.">
        <Select ariaLabel="Candidate" selectedOption={candidateRef ? { label: candidateRef, value: candidateRef } : null} placeholder="Select a candidate"
          empty="No candidates in this scope yet" statusType={candidates.isLoading ? "loading" : "finished"}
          options={(candidates.data ?? []).map(item => ({ label: item.candidate_ref, value: item.candidate_ref, description: item.state }))} onChange={({ detail }) => setCandidateRef(detail.selectedOption.value!)} />
      </FormField>
      <FormField label="Agent" description="Optional. The agent explains the deterministic review and drafts fixes; it never decides or writes.">
        <RadioGroup ariaLabel="Agent" value={reviewAgent} onChange={({ detail }) => setReviewAgent(detail.value as typeof reviewAgent)} items={[
          { value: "", label: "No agent", description: "Deterministic review only." },
          { value: "build_review", label: "Build Review agent" },
          { value: "iam_review", label: "IAM Review agent", description: "Explains the IAM Access Analyzer findings." },
        ]} />
      </FormField>
      <FormField label="Declared uses (JSON)" description="The model, tool and MCP server IDs the candidate calls."><Textarea ariaLabel="Declared uses" value={uses} onChange={({ detail }) => setUses(detail.value)} /></FormField>
      <FormField label="IAM analysis report (JSON, optional)" description="The Access Analyzer report your CI attaches. Without it every IAM check stays unknown."><Textarea ariaLabel="IAM analysis report" value={iamReport} onChange={({ detail }) => setIamReport(detail.value)} /></FormField>
      {!canReview && <Alert type="info">The agent review needs the Build read grant.</Alert>}
      <ErrorMessage error={candidates.error ?? review.error} />
      <Button variant="primary" disabled={!canReview || !candidateRef || !spokeScope.data} loading={review.isPending} onClick={() => review.mutate()}>Run the review</Button>
      {review.data && <SpaceBetween size="m">
        {review.data.proposal && <section className="onboard-proposal" aria-label="Agent proposal">
          <SpaceBetween size="s">
            <Header variant="h3" description={`Status: ${review.data.proposal.status}${review.data.proposal.model_ref ? ` · ${review.data.proposal.model_ref}` : ""}`}>{review.data.proposal.agent_id === "iam_review" ? "IAM Review agent" : "Build Review agent"} proposes</Header>
            <Box>{review.data.proposal.summary}</Box>
            {review.data.proposal.recommendations.length > 0 && <ul className="onboard-list">{review.data.proposal.recommendations.map(item => <li key={item}>{item}</li>)}</ul>}
            <Box variant="small" color="text-body-secondary">Reviews, suggests, drafts. It never approves and never writes into your repository; you apply the fixes there. The deterministic checks are the gate.</Box>
          </SpaceBetween>
        </section>}
        <Table variant="embedded" header={<Header variant="h3" counter={`(${ruleResults(review.data.review).length})`}
          actions={review.data.passed ? <StatusIndicator type="success">Passed</StatusIndicator> : <StatusIndicator type="error">Blocked</StatusIndicator>}>Review findings</Header>}
          ariaLabels={{ tableLabel: "Review findings" }} items={ruleResults(review.data.review)} columnDefinitions={resultColumns} empty="No rule results." />
        <Box variant="small">Review digest <Ref value={review.data.review_digest} /></Box>
      </SpaceBetween>}
      {next("proofs")}
    </SpaceBetween>,
    proofs: <SpaceBetween size="m">
      {!effective ? needRules : <Table variant="embedded" header={<Box color="text-body-secondary">The resolved CI baseline: the hub gates plus the spoke&apos;s additions.</Box>}
        ariaLabels={{ tableLabel: "Required proofs" }} items={gateRows(effective.ci_cd)} columnDefinitions={[
          { id: "proof", header: "Proof", cell: item => item.proof },
          { id: "producer", header: "Produced by", cell: item => item.producer },
        ]} empty="No CI gates required." />}
      <SpaceBetween size="s">
        <Header variant="h3">IAM analysis</Header>
        {review.data ? <SpaceBetween size="s">
          <KeyValuePairs columns={2} items={[
            { label: "Hub edition mode", value: <span className="onboard-tag">{review.data.review.iam_analysis}</span> },
            { label: "What it means", value: iamModeLabel(review.data.review.iam_analysis) },
          ]} />
          <Table variant="embedded" ariaLabels={{ tableLabel: "IAM analysis checks" }} items={iamResults(review.data.review)} columnDefinitions={resultColumns} />
        </SpaceBetween> : <Box color="text-body-secondary">Run the agent review in step 5 to see the IAM analysis checks and the hub edition&apos;s mode.</Box>}
      </SpaceBetween>
      <FormField label="Composed system" description="A local composition check; workload tests run in your CI.">
        <Select ariaLabel="Composed system" selectedOption={systemRef ? { label: systemRef, value: systemRef } : null} placeholder="Select a system"
          options={(systems.data ?? []).map(item => ({ label: item.system_ref, value: item.system_ref }))} onChange={({ detail }) => setSystemRef(detail.selectedOption.value!)} />
      </FormField>
      <ErrorMessage error={systems.error ?? composition.error} />
      <Button disabled={!canTest || !systemRef} loading={composition.isPending} onClick={() => composition.mutate()}>Check composition</Button>
      {composition.data && <Box>Composition check <Ref value={composition.data.job_ref} />: <Status value={composition.data.terminal_outcome ?? composition.data.state} /></Box>}
      {next("package")}
    </SpaceBetween>,
    package: <SpaceBetween size="m">
      {!effective ? needRules : <SpaceBetween size="l">
        <KeyValuePairs columns={2} items={[
          { label: "Packaging", value: effective.ci_cd.packaging_required ? "required" : "not required" },
          { label: "Signing", value: effective.ci_cd.signing_required ? "required: the gate accepts only a KMS-signed package" : "not required" },
        ]} />
        <Table variant="embedded" header={<Header variant="h3">Keys and storage</Header>} ariaLabels={{ tableLabel: "Keys and storage" }}
          items={keyRows(effective.bundle.keys_storage)} columnDefinitions={[
            { id: "name", header: "Rule", cell: item => item.name },
            { id: "value", header: "Value", cell: item => item.name === "KMS key" ? <Ref value={item.value} /> : item.value },
          ]} />
      </SpaceBetween>}
      <Alert type="info">Your CI packages, signs and creates the use-case keys under these rules. Below: what the approved hook-up of this use case and stage pins, read back from S3 and KMS.</Alert>
      <Button disabled={!canReview || !useCaseRef.trim()} loading={packageView.isFetching} onClick={() => packageView.refetch()}>Load package and keys</Button>
      {packageView.error && <ErrorMessage error={packageView.error} />}
      {packageView.data && <SpaceBetween size="l">
        <KeyValuePairs columns={3} items={[
          { label: "Kit digest", value: <Ref value={packageView.data.kit_digest} /> },
          { label: "Signed image digest", value: <Ref value={packageView.data.package_digest} /> },
          { label: "Image", value: <Ref value={packageView.data.image_uri ?? "not in the signed parameters"} /> },
        ]} />
        <Table variant="embedded" header={<Header variant="h3">Kit artifacts</Header>} ariaLabels={{ tableLabel: "Kit artifacts" }}
          items={packageView.data.artifacts} columnDefinitions={[
            { id: "name", header: "Artifact", cell: item => item.name },
            { id: "status", header: "Check", cell: item => <Status value={item.status} /> },
            { id: "sha256", header: "sha256", cell: item => <Ref value={item.sha256} /> },
            { id: "version", header: "S3 version", cell: item => <Ref value={item.version_id} /> },
            { id: "detail", header: "Detail", cell: item => item.detail || "none" },
          ]} />
        <Table variant="embedded" header={<Header variant="h3">Use-case keys</Header>} ariaLabels={{ tableLabel: "Use-case keys" }}
          items={packageView.data.keys} empty="No key bound yet: the stage stack is not deployed, or the signed parameters are missing or differ." columnDefinitions={[
            { id: "arn", header: "Key", cell: item => <Ref value={item.key_arn} /> },
            { id: "state", header: "State", cell: item => <Status value={item.key_state} /> },
            { id: "rotation", header: "Rotation", cell: item => item.rotation_enabled ? `on, every ${item.rotation_period_days ?? "?"} days` : "off" },
            { id: "alias", header: "Alias", cell: item => item.alias ?? "none (referenced by ARN)" },
          ]} />
      </SpaceBetween>}
      {next("submit")}
    </SpaceBetween>,
    submit: <SpaceBetween size="m">
      <FormField label="Stage"><Input ariaLabel="Stage" value={stage} onChange={({ detail }) => setStage(detail.value)} /></FormField>
      <FormField label="Signed kit envelope (base64)"><Textarea ariaLabel="Signed kit envelope" value={envelope} onChange={({ detail }) => setEnvelope(detail.value)} /></FormField>
      <FormField label="Flow inputs (the S3 pins from your CI)"><Textarea ariaLabel="Flow inputs" value={inputs} onChange={({ detail }) => setInputs(detail.value)} /></FormField>
      {!canSubmit && <Alert type="info">Submitting a kit needs the hook-up prepare grant.</Alert>}
      <ErrorMessage error={submit.error ?? hookup.error} />
      <Button variant="primary" disabled={!canSubmit || !useCaseRef.trim() || Boolean(kitEnvelopeProblem(envelope))} loading={submit.isPending} onClick={() => submit.mutate()}>Submit</Button>
      {submit.data && <Alert type="success">Submitted <Ref value={submit.data.hookup_ref} />. An Executor approves the stage; status: <Status value={hookup.data?.status ?? "submitted"} /></Alert>}
      {next("try")}
    </SpaceBetween>,
    try: <SpaceBetween size="m">
      <FormField label="Message" description="One governed call: the agent reaches its tools and models only through the Gateway."><Textarea ariaLabel="Message" value={prompt} onChange={({ detail }) => setPrompt(detail.value)} /></FormField>
      <ErrorMessage error={attempt.error} />
      <Button variant="primary" disabled={!canTest || !useCaseRef.trim() || !prompt.trim()} loading={attempt.isPending} onClick={() => attempt.mutate()}>Try the agent</Button>
      {attempt.data && <Container header={<Header variant="h3">Answer (HTTP {attempt.data.status_code})</Header>}><SpaceBetween size="s">
        <Box variant="code">{attempt.data.answer}</Box>{attempt.data.request_id && <Box>Request <Ref value={attempt.data.request_id} /></Box>}
      </SpaceBetween></Container>}
      <RouterLink to={myUseCasesHref}>Open My use cases</RouterLink>
    </SpaceBetween>,
  };
  return <SpaceBetween size="l">
    <Header variant="h1" description="Bring your code. Prove it against the hub and spoke rules. Package it signed in your CI. Submit it, then try it.">Onboard a build</Header>
    <Tabs ariaLabel="Onboarding steps" activeTabId={step} onChange={({ detail }) => setStep(detail.activeTabId as StepId)}
      tabs={steps.map((item, index) => ({ id: item.id, label: `${index + 1} ${item.title}`, content: <Container header={<Header variant="h2" actions={panels[item.id].readOnly ? viewOnly : undefined}>{panels[item.id].title}</Header>}>{content[item.id]}</Container> }))} />
  </SpaceBetween>;
}
