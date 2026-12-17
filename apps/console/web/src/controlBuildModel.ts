import type { AgenticSystem, ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";

export type ControlCapability = {
  id: string;
  title: string;
  field: keyof ControlProfile;
  multiple?: boolean;
  group: string;
  description: string;
  path: string;
  includesMode?: boolean;
};

/** The editor binds SDK capability profiles; their adopter owns policy execution. */
export const CONTROL_CAPABILITIES: ControlCapability[] = [
  { id: "identity", title: "Identity", field: "identity_profile_ref", group: "Access and safety", description: "Which identity profile governs agents and their callers?", path: "M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM5 21v-3a7 7 0 0 1 14 0v3" },
  { id: "policies", title: "Policies", field: "policy_profile_refs", multiple: true, includesMode: true, group: "Access and safety", description: "Bind the authorization and enterprise policy profiles.", path: "M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3ZM8 12l3 3 5-6" },
  { id: "contracts", title: "Contracts", field: "contract_profile_refs", multiple: true, group: "Access and safety", description: "Set the shared contract profiles used at system boundaries.", path: "M7 3H4v18h3M17 3h3v18h-3M10 8l-3 4 3 4M14 8l3 4-3 4" },
  { id: "guardrails", title: "Guardrails", field: "guardrail_profile_refs", multiple: true, group: "Access and safety", description: "Bind the safety profiles implemented by your adopter.", path: "M4 4v16M20 4v16M4 8h16M4 16h16M8 8v8M16 8v8" },
  { id: "context", title: "Context", field: "context_profile_ref", group: "Knowledge and operations", description: "Choose the shared context governance profile.", path: "M4 4h16v12H9l-5 4V4ZM8 8h8M8 12h5" },
  { id: "rate-limits", title: "Rate limits", field: "rate_limit_profile_refs", multiple: true, group: "Knowledge and operations", description: "Bind capacity and request limit profiles.", path: "M4 18a9 9 0 1 1 16 0M12 14l5-5M7 18h10" },
  { id: "finops", title: "FinOps", field: "finops_profile_ref", group: "Knowledge and operations", description: "Choose the shared budget and cost governance profile.", path: "M12 3v18M17 7H9a3 3 0 0 0 0 6h6a3 3 0 0 1 0 6H6" },
  { id: "hitl", title: "Human review", field: "hitl_profile_ref", group: "Knowledge and operations", description: "Bind the human review and escalation profile.", path: "M7 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM2 17v-2a5 5 0 0 1 10 0v2M15 12l2 2 4-5M15 19h6" },
  { id: "observability", title: "Observability", field: "observability_profile_ref", group: "Delivery and visibility", description: "Choose the profile for telemetry and trace collection.", path: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12ZM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z" },
  { id: "health", title: "Health", field: "health_profile_ref", group: "Delivery and visibility", description: "Bind the health evidence and freshness profile.", path: "M2 12h5l3-7 4 14 3-7h5" },
  { id: "ci", title: "CI verification", field: "ci_profile_ref", group: "Delivery and visibility", description: "Choose the required checks used to certify a candidate.", path: "M4 4h16v16H4V4ZM8 12l3 3 5-6" },
  { id: "cd", title: "CD promotion", field: "cd_profile_ref", group: "Delivery and visibility", description: "Bind the delivery and promotion gate profile.", path: "M4 18h16M12 18V4M7 9l5-5 5 5" },
  { id: "deployment", title: "Deployment", field: "deployment_profile_ref", group: "Delivery and visibility", description: "Choose the planning, recovery, and verification profile.", path: "M3 6h18v5H3V6ZM3 15h18v5H3v-5ZM7 8h1M7 17h1M17 11v4" },
];

export function referenceList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : typeof value === "string" && value ? [value] : [];
}

export function capabilityPatch(text: string, capability: ControlCapability): { patch?: Record<string, unknown>; error: string } {
  try {
    const value: unknown = JSON.parse(text);
    if (!value || typeof value !== "object" || Array.isArray(value)) return { error: "Use a JSON object for this capability." };
    const record = value as Record<string, unknown>, keys = Object.keys(record);
    const allowed = capability.includesMode ? [capability.field, "mode"] : [capability.field];
    if (!keys.includes(capability.field) || keys.some(key => !allowed.includes(key))) return { error: `This capability editor accepts only ${allowed.join(" and ")}.` };
    if (capability.includesMode && "mode" in record && !["enforce", "canary", "log_only"].includes(record.mode as string)) return { error: "Choose enforce, canary, or log_only for the control mode." };
    const field = record[capability.field];
    if (capability.multiple) {
      if (!Array.isArray(field) || field.some(item => typeof item !== "string" || !item.trim()) || new Set(field).size !== field.length) return { error: "Use a list of unique, nonempty profile references." };
    } else if (field !== null && (typeof field !== "string" || !field.trim())) return { error: "Use a nonempty profile reference, or null to clear the binding." };
    return { patch: value as Record<string, unknown>, error: "" };
  } catch {
    return { error: "Invalid JSON. Check quotation marks, commas, and brackets." };
  }
}

export function lockedBuildFields(system: AgenticSystem): Record<string, string> {
  return {
    application_ref: system.application_ref,
    system_ref: system.system_ref,
    environment: system.environment,
    control_profile_ref: system.control_profile_ref,
    control_profile_digest: system.control_profile_digest,
  };
}

export function buildBindingError(value: unknown, system: AgenticSystem): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "Enter a JSON object for this system.";
  for (const [field, reference] of Object.entries(lockedBuildFields(system))) {
    if ((value as Record<string, unknown>)[field] !== reference) {
      return field.startsWith("control_profile")
        ? "Universal controls are locked. Use Bind active controls to adopt the administrator's active version."
        : `Keep ${field} set to ${reference}. This editor updates the selected resource.`;
    }
  }
  return "";
}

/** Text remains editable when it cannot safely drive the visual workspace. */
export function hasVisualSystemShape(value: unknown): value is AgenticSystem {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  const stringList = (field: unknown) => Array.isArray(field) && field.every(item => typeof item === "string");
  if (![record.entry_boundaries, record.evaluation_profile_refs, record.runtime_requirements, record.output_contract_refs].every(stringList)) return false;
  if (!Array.isArray(record.agents) || !Array.isArray(record.edges)) return false;
  if (!record.agents.every(agent => agent && typeof agent === "object" && !Array.isArray(agent) && typeof agent.agent_ref === "string"
    && agentFields.every(([field]) => field === "memory_profile_ref" ? agent[field] === null || typeof agent[field] === "string" : typeof agent[field] === "string")
    && stringList(agent.capability_refs))) return false;
  return record.edges.every(edge => edge && typeof edge === "object" && !Array.isArray(edge)
    && ["edge_ref", "source_ref", "target_ref", "operation", "authorization_action", "input_contract_ref", "output_contract_ref"].every(field => typeof edge[field] === "string")
    && ["termination_condition_ref", "verifier_agent_ref"].every(field => edge[field] === null || typeof edge[field] === "string")
    && (edge.max_iterations === null || Number.isInteger(edge.max_iterations)) && stringList(edge.context_fields));
}

export type BuildAbility = "agents" | "connections" | "evaluation" | "runtime" | "boundaries";
type Selection = { agentRef?: string; edgeRef?: string };

export function buildFocusConfig(system: AgenticSystem | undefined, ability: BuildAbility, selection: Selection = {}) {
  if (ability === "agents") return system?.agents.find(item => item.agent_ref === selection.agentRef) ?? system?.agents[0];
  if (ability === "connections") return system?.edges.find(item => item.edge_ref === selection.edgeRef) ?? system?.edges[0];
  if (ability === "evaluation") return { evaluation_profile_refs: system?.evaluation_profile_refs ?? [] };
  if (ability === "runtime") return { runtime_requirements: system?.runtime_requirements ?? [] };
  return { entry_boundaries: system?.entry_boundaries ?? [], output_contract_refs: system?.output_contract_refs ?? [] };
}

/** A focused editor can update its workload configuration, never universal bindings. */
export function applyBuildFocusJSON(system: AgenticSystem, ability: BuildAbility, text: string, selection: Selection = {}): { value?: AgenticSystem; error: string } {
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { return { error: "Invalid JSON. Check quotation marks, commas, and brackets." }; }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { error: "Enter a JSON object for this capability." };
  const current = buildFocusConfig(system, ability, selection);
  if (!current) return { error: "Select an agent or connection before editing its configuration." };
  const value = parsed as Record<string, unknown>, allowed = new Set(Object.keys(current));
  if (Object.keys(value).some(key => !allowed.has(key))) return { error: "This capability editor accepts only the displayed configuration fields. Universal controls are locked." };
  if ([...allowed].some(key => !(key in value))) return { error: "Keep the complete configuration shape, including the reference lists and nullable fields." };
  if (ability === "agents" && value.agent_ref !== (current as Record<string, unknown>).agent_ref) return { error: "Keep agent_ref set to the selected agent. Update topology references together in the full manifest." };
  if (ability === "connections" && value.edge_ref !== (current as Record<string, unknown>).edge_ref) return { error: "Keep edge_ref set to the selected connection." };
  const next = ability === "agents"
    ? { ...system, agents: system.agents.map(item => item.agent_ref === value.agent_ref ? value : item) }
    : ability === "connections" ? { ...system, edges: system.edges.map(item => item.edge_ref === value.edge_ref ? value : item) }
    : { ...system, ...value };
  if (!hasVisualSystemShape(next)) return { error: "Keep the complete configuration shape, including the reference lists and nullable fields." };
  const bindingError = buildBindingError(next, system);
  return bindingError ? { error: bindingError } : { value: next, error: "" };
}

export const agentFields = [
  ["registry_manifest_ref", "Registry manifest"],
  ["prompt_bundle_ref", "Prompt bundle"],
  ["input_contract_ref", "Input contract"],
  ["output_contract_ref", "Output contract"],
  ["context_profile_ref", "Context requirement"],
  ["identity_requirement_ref", "Identity requirement"],
  ["inference_requirement_ref", "Inference requirement"],
  ["runtime_requirement_ref", "Runtime requirement"],
  ["memory_profile_ref", "Memory profile"],
] as const;

export const edgeFields = [
  ["operation", "Operation"],
  ["authorization_action", "Authorization action"],
  ["input_contract_ref", "Input contract"],
  ["output_contract_ref", "Output contract"],
  ["termination_condition_ref", "Termination condition"],
] as const;

/** Console-owned delivery intent. It supplements, never rewrites, SDK bindings. */
export type BuildSetupInput = Wire.BuildSetupUpdate;
export type BuildSetupView = Wire.BuildSetupProjection;
export function setupInput(view: BuildSetupView): BuildSetupInput {
  const setup = view.setup;
  return {
    expected_version: setup?.version ?? 0,
    use_case: setup?.use_case ?? "",
    owner_ref: setup?.owner_ref ?? "",
    runtime_ref: setup?.runtime_ref ?? view.choices.runtime_refs[0] ?? "",
    sdk_ref: setup?.sdk_ref ?? view.choices.sdk_refs[0] ?? "",
    orchestration_ref: setup?.orchestration_ref ?? view.choices.orchestration_refs[0] ?? "",
    identity_ref: setup?.identity_ref ?? view.choices.identity_refs[0] ?? "",
    budget_profile_ref: setup?.budget_profile_ref ?? view.choices.budget_profile_refs[0] ?? null,
    required_gate_refs: setup?.required_gate_refs ?? [...view.mandatory_gate_refs],
    evaluation_profile_refs: setup?.evaluation_profile_refs ?? [...view.mandatory_evaluation_profile_refs],
  };
}
export function buildSetupError(value: unknown, view: BuildSetupView, expectedVersion: number): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "Use a JSON object for delivery setup.";
  const record = value as Record<string, unknown>;
  const fields = Object.keys(setupInput(view));
  if (Object.keys(record).some(key => !fields.includes(key)) || fields.some(key => !(key in record))) return "Keep the complete delivery setup shape. System ownership and universal controls cannot be added or changed here.";
  if (record.expected_version !== expectedVersion) return "Keep the reviewed setup version. Reload setup after a concurrent change.";
  if (!Number.isInteger(record.expected_version) || (record.expected_version as number) < 0) return "The setup version must be a nonnegative integer.";
  if (typeof record.use_case !== "string" || !record.use_case.trim() || typeof record.owner_ref !== "string" || !record.owner_ref.trim()) return "Enter the use case and accountable owner.";
  for (const [field, choices] of [
    ["runtime_ref", view.choices.runtime_refs], ["sdk_ref", view.choices.sdk_refs],
    ["orchestration_ref", view.choices.orchestration_refs], ["identity_ref", view.choices.identity_refs],
  ] as const) if (typeof record[field] !== "string" || !choices.includes(record[field] as string)) return `Choose an adopter-supported ${field.replace("_ref", "").replaceAll("_", " ")}.`;
  if (record.budget_profile_ref !== null && (typeof record.budget_profile_ref !== "string" || !view.choices.budget_profile_refs.includes(record.budget_profile_ref))) return "Choose an adopter-supported budget profile.";
  for (const [field, choices, mandatory] of [
    ["required_gate_refs", view.choices.gate_refs, view.mandatory_gate_refs],
    ["evaluation_profile_refs", view.choices.evaluation_profile_refs, view.mandatory_evaluation_profile_refs],
  ] as const) {
    const refs = record[field];
    if (!Array.isArray(refs) || refs.some(ref => typeof ref !== "string" || !choices.includes(ref)) || new Set(refs).size !== refs.length) return "Choose unique, adopter-supported CI gates and evaluations.";
    if (mandatory.some(ref => !refs.includes(ref))) return "Inherited CI gates and evaluations are required and cannot be removed.";
  }
  return "";
}
