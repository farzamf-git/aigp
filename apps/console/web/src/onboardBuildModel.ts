// Builder › Onboard a build (plan WP BLD-3): the steps from a new use case to its first governed call.
// Pure rules only; the screen (OnboardBuild.tsx) calls the existing onboarding and EXE-1 hook-up routes.
import type * as Wire from "./contracts.generated";

// What a build onboards: a use case, or an MCP server shared by the hub or attached per spoke.
export type BuildKind = "use-case" | "mcp-shared" | "mcp-spoke";
// The BLD-1 kit kinds; an MCP server kit also names its level (hub = shared, spoke = spoke).
export type KitKind = { kind: "use_case" } | { kind: "mcp_server"; level: "hub" | "spoke" };

// The build kind choices the first step shows.
export const buildKinds: { value: BuildKind; label: string; description: string }[] = [
  { value: "use-case", label: "Use case", description: "An agent use case in your spoke." },
  { value: "mcp-spoke", label: "MCP server (spoke)", description: "A server your spoke's agents call, attached per spoke." },
  { value: "mcp-shared", label: "MCP server (shared)", description: "A shared server built by a platform team, attached once per hub." },
];

// The kit kind the route expects for a build kind.
export function kitKind(kind: BuildKind): KitKind {
  return kind === "use-case" ? { kind: "use_case" } : { kind: "mcp_server", level: kind === "mcp-shared" ? "hub" : "spoke" };
}

// The prototype's eight Build steps (docs/platform-planes.html, Builder › Onboard a build), then the first call.
export const steps = [
  { id: "create", title: "Use case" },
  { id: "repository", title: "Repository" },
  { id: "rules", title: "Hub and spoke rules" },
  { id: "memory", title: "Memory" },
  { id: "review", title: "Agent review" },
  { id: "proofs", title: "Proofs" },
  { id: "package", title: "Package" },
  { id: "submit", title: "Submit" },
  { id: "try", title: "Try the agent" },
] as const;
export type StepId = typeof steps[number]["id"];

// An AWS CodeConnections connection ARN: a reference only, AIGP creates no connection resource.
const CONNECTION_ARN = /^arn:aws[a-z-]*:(codeconnections|codestar-connections):[a-z0-9-]+:[0-9]{12}:connection\/[0-9a-f-]{36}$/;
const REPOSITORY = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
// The source repository a build registers: a connection ARN, owner/name and the branch the CI builds.
export type RepositoryLink = { connectionArn: string; repository: string; branch: string };

// The first problem with a repository link, or null when it is valid.
export function repositoryLinkProblem(link: RepositoryLink): string | null {
  if (!CONNECTION_ARN.test(link.connectionArn.trim())) return "Enter an AWS CodeConnections connection ARN.";
  if (!REPOSITORY.test(link.repository.trim())) return "Enter the repository as owner/name.";
  if (!/^[A-Za-z0-9._/-]{1,255}$/.test(link.branch.trim())) return "Enter the branch the CI builds.";
  return null;
}

// The registered source repository reference: the connection plus owner/name@branch, never a credential.
export const repositoryRef = (link: RepositoryLink) =>
  `${link.connectionArn.trim()}#${link.repository.trim()}@${link.branch.trim()}`;

// The first step's inputs, and the first problem with them (null when valid).
export type CreateValues = { name: string; useCaseRef: string };
export function createProblem(values: CreateValues, policyChosen: boolean): string | null {
  if (!policyChosen) return "Choose the spoke allocation policy.";
  if (!values.name.trim()) return "Enter the application name.";
  if (!/^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$/.test(values.useCaseRef.trim())) return "Enter a use case reference (letters, digits, : . _ -).";
  return null;
}

// Rules shown view only: the hub bundle is inherited (locked); the spoke's effective() result adds to it.
export type RuleRow = { name: string; origin: "hub (inherited)" | "spoke (effective)"; detail: string };
export function ruleRows(effective: Wire.EffectiveControls): RuleRow[] {
  const spoke = "spoke (effective)" as const;
  return [
    { name: "Hub bundle", origin: "hub (inherited)", detail: effective.hub_ref },
    { name: "Spoke bundle", origin: spoke, detail: effective.spoke_ref },
    ...effective.models.map(model => ({ name: "Model", origin: spoke, detail: model.model_id })),
    ...effective.tools.map(tool => ({ name: "Tool", origin: spoke, detail: tool.tool_id })),
    ...effective.mcp_servers.map(server => ({ name: "MCP server", origin: spoke, detail: server.server_id })),
  ];
}

// Base64 of the Build-signed DSSE envelope, as the EXE-1 route expects it.
export function kitEnvelopeProblem(envelope: string): string | null {
  const value = envelope.trim();
  if (!value) return "Paste the signed kit envelope from your CI.";
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(value) || value.length % 4 !== 0) return "The kit envelope must be base64.";
  return null;
}

// The EXE-1 hook-up prepare body for one stage attempt with the signed kit envelope.
export function hookupRequest(applicationRef: string, useCaseRef: string, stage: string, attemptSeq: number, envelope: string) {
  return { application_ref: applicationRef, use_case_ref: useCaseRef, stage, attempt_seq: attemptSeq, kit_envelope: envelope.trim(), inputs: {} };
}

// The journey ends in Builder › My use cases.
export const myUseCasesHref = "/dashboard?dashboard=usecases";

// Step 4 Memory, read only: the effective bundle's memory rules. No Console route writes a strategy yet.
export type MemoryRow = { memory: "Short-term" | "Long-term"; strategy: string };
const days = (value: number | null | undefined) => value == null ? "no expiry set" : `${value} days`;
export function memoryRows(rules: Wire.MemoryRules): MemoryRow[] {
  return [
    { memory: "Short-term", strategy: `session events, expiry ${days(rules.event_expiry_days)}` },
    ...rules.strategies.map(item => ({ memory: "Long-term" as const,
      strategy: `${item.type} · ${item.name} · records ${days(item.record_expiry_days ?? rules.record_expiry_days)}` })),
  ];
}
// Step 6 Proofs: the resolved CI gates and the AWS service that produces each one.
const GATES: Record<Wire.CiGate, { proof: string; producer: string }> = {
  tests: { proof: "Tests", producer: "CodeBuild" },
  contracts: { proof: "Contract tests for every tool", producer: "CodeBuild" },
  config: { proof: "Contract and config checks", producer: "CodeBuild" },
  security: { proof: "Security review, no high findings", producer: "AWS Security Agent" },
  iam_analysis: { proof: "IAM analysis: validation, custom checks, external and unused access", producer: "IAM Access Analyzer" },
  evaluations: { proof: "Evaluations", producer: "AgentCore Evaluations" },
};
// The resolved CI gates as table rows with their proof and producer.
export const gateRows = (ci: Wire.CiCdBaseline) => ci.ci_required_gates.map(gate => ({ gate, ...GATES[gate] }));

// The hub edition's IAM analysis mode (BuildReview.iam_analysis). Required checks always block; the mode
// decides only the advisory ones (no new access, unused access, external access).
export const iamModeLabel = (mode: Wire.BuildReview["iam_analysis"]) => mode === "block"
  ? "Blocks: every IAM finding fails the build."
  : "Report only: advisory findings (no new access, unused, external access) are reported; validation errors, a missing permissions boundary and hub-denied actions still block.";
// Build review results split into IAM analysis results and the other rule results.
export const iamResults = (review: Wire.BuildReview) => review.results.filter(item => item.source === "iam");
export const ruleResults = (review: Wire.BuildReview) => review.results.filter(item => item.source !== "iam");
// "iam:check_access_not_granted" -> "check access not granted"
export const ruleLabel = (ruleId: string) => ruleId.replace(/^[a-z]+:/, "").replaceAll("_", " ");

// Step 7 Package and keys, read only: the bundle's key and storage rules. Package and sign run in your CI.
export function keyRows(rules: Wire.KeysStorageRules) {
  return [
    { name: "Customer managed keys", value: rules.customer_managed_keys_required ? "required" : "not required" },
    { name: "Encryption required for", value: rules.encryption_required_resource_types.join(", ") || "none listed" },
    { name: "Key policy pattern", value: rules.key_policy_pattern_ref ?? "none set" },
    { name: "Retention", value: rules.retention_days == null ? "none set" : `${rules.retention_days} days` },
    ...rules.kms_key_arns.map(arn => ({ name: "KMS key", value: arn })),
  ];
}
