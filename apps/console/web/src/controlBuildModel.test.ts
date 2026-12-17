import { describe, expect, it } from "vitest";
import { applyBuildFocusJSON, buildBindingError, buildFocusConfig, buildSetupError, capabilityPatch, CONTROL_CAPABILITIES, hasVisualSystemShape, lockedBuildFields, setupInput, type BuildSetupView } from "./controlBuildModel";
import type { AgenticSystem } from "./api";

const system = {
  application_ref: "application:payments", system_ref: "system:payments", environment: "prod",
  control_profile_ref: "control:enterprise@4", control_profile_digest: `sha256:${"a".repeat(64)}`,
} as AgenticSystem;
const composed: AgenticSystem = {
  ...system, schema_version: "1.0", version: 1,
  entry_boundaries: ["entry:payments"], evaluation_profile_refs: ["evaluation:payments"],
  runtime_requirements: ["runtime:payments"], output_contract_refs: ["contract:response"],
  agents: ["agent:payments", "agent:verifier"].map(agent_ref => ({
    agent_ref, registry_manifest_ref: "registry:payments", prompt_bundle_ref: "prompt:payments",
    context_profile_ref: "context:workload", identity_requirement_ref: "identity:workload",
    inference_requirement_ref: "inference:payments", runtime_requirement_ref: "runtime:payments",
    input_contract_ref: "contract:request", output_contract_ref: "contract:response",
    memory_profile_ref: null, capability_refs: ["capability:payments"],
  })),
  edges: [{
    edge_ref: "edge:entry", source_ref: "entry:payments", target_ref: "agent:payments",
    operation: "respond", authorization_action: "payments:respond",
    input_contract_ref: "contract:request", output_contract_ref: "contract:response",
    context_fields: ["correlation_id"], max_iterations: null,
    termination_condition_ref: null, verifier_agent_ref: null,
  }],
};

describe("visual configuration boundaries", () => {
  it("cannot use one capability editor to alter unrelated capabilities", () => {
    const identity = CONTROL_CAPABILITIES.find(item => item.id === "identity")!;
    expect(capabilityPatch('{"identity_profile_ref":"identity:enterprise","mode":"log_only"}', identity).error).toContain("only identity_profile_ref");
    expect(capabilityPatch('{"identity_profile_ref":"identity:enterprise"}', identity).patch).toEqual({ identity_profile_ref: "identity:enterprise" });
  });
  it("rejects duplicate, empty, and malformed collection references before mutating the editor", () => {
    const policies = CONTROL_CAPABILITIES.find(item => item.id === "policies")!;
    for (const text of ['{"policy_profile_refs":["policy:a","policy:a"]}', '{"policy_profile_refs":[""]}', '{"policy_profile_refs":"policy:a"}']) {
      expect(capabilityPatch(text, policies).error).toBeTruthy();
    }
    expect(capabilityPatch('{"policy_profile_refs":[]}', policies).patch).toEqual({ policy_profile_refs: [] });
  });
  it("locks enterprise binding and system ownership in editable Build JSON", () => {
    expect(buildBindingError({ ...system, version: 5 }, system)).toBe("");
    for (const [field, ref] of Object.entries(lockedBuildFields(system))) {
      expect(buildBindingError({ ...system, [field]: `${ref}:changed` }, system)).toBeTruthy();
    }
  });
  it("keeps the SDK's 13 capabilities discoverable without inventing policy payloads", () => {
    expect(CONTROL_CAPABILITIES).toHaveLength(13);
    expect(new Set(CONTROL_CAPABILITIES.map(item => item.field)).size).toBe(13);
    expect(CONTROL_CAPABILITIES.every(item => item.field.endsWith("_ref") || item.field.endsWith("_refs"))).toBe(true);
  });
  it("keeps malformed nested JSON from crashing the visual workspace", () => {
    const minimal = { agents: [], edges: [], entry_boundaries: [], evaluation_profile_refs: [], runtime_requirements: [], output_contract_refs: [] };
    expect(hasVisualSystemShape(minimal)).toBe(true);
    for (const patch of [{ agents: [null] }, { agents: [{ agent_ref: "agent:a" }] }, { edges: [false] }, { entry_boundaries: [null] }]) {
      expect(hasVisualSystemShape({ ...minimal, ...patch })).toBe(false);
    }
  });
  it("allows the policy capability to express the SDK mode, without granting other capabilities that authority", () => {
    const policies = CONTROL_CAPABILITIES.find(item => item.id === "policies")!;
    expect(capabilityPatch('{"policy_profile_refs":["policy:a"],"mode":"canary"}', policies).error).toBe("");
    expect(capabilityPatch('{"policy_profile_refs":["policy:a"],"mode":"off"}', policies).error).toContain("Choose");
  });
  it("applies focused workload edits without changing enterprise controls, neighboring agents, or the source system", () => {
    const original = JSON.stringify(composed);
    const selected = buildFocusConfig(composed, "agents", { agentRef: "agent:verifier" });
    const result = applyBuildFocusJSON(composed, "agents", JSON.stringify({ ...selected, prompt_bundle_ref: "prompt:verifier-v2", context_profile_ref: "context:verifier" }), { agentRef: "agent:verifier" });
    expect(result.error).toBe("");
    expect(result.value?.agents[1].prompt_bundle_ref).toBe("prompt:verifier-v2");
    expect(result.value?.agents[1].context_profile_ref).toBe("context:verifier");
    expect(result.value?.agents[0]).toEqual(composed.agents[0]);
    expect(result.value && lockedBuildFields(result.value)).toEqual(lockedBuildFields(composed));
    expect(JSON.stringify(composed)).toBe(original);
  });
  it("cannot inject a universal binding or a neighboring capability through focused JSON", () => {
    const selected = buildFocusConfig(composed, "agents");
    expect(applyBuildFocusJSON(composed, "agents", JSON.stringify({ ...selected, control_profile_ref: "control:bypass@1" })).error).toContain("locked");
    expect(applyBuildFocusJSON(composed, "runtime", JSON.stringify({ runtime_requirements: [], evaluation_profile_refs: [] })).error).toContain("locked");
    expect(applyBuildFocusJSON(composed, "agents", JSON.stringify({ ...selected, agent_ref: "agent:verifier" })).error).toContain("selected agent");
    expect(applyBuildFocusJSON(composed, "boundaries", "{}").error).toContain("complete");
  });
  it("updates a connection's destination in generated text while preserving its ownership and governance binding", () => {
    const selected = buildFocusConfig(composed, "connections");
    const result = applyBuildFocusJSON(composed, "connections", JSON.stringify({ ...selected, target_ref: "agent:verifier" }));
    expect(result.value?.edges[0].target_ref).toBe("agent:verifier");
    expect(result.value?.edges[0].edge_ref).toBe("edge:entry");
    expect(result.value && lockedBuildFields(result.value)).toEqual(lockedBuildFields(composed));
    expect(composed.edges[0].target_ref).toBe("agent:payments");
  });
});

describe("delivery setup authority", () => {
  const view = {
    setup: null,
    choices: { runtime_refs: ["runtime:python@1"], sdk_refs: ["sdk:aigp@0.2.1"], orchestration_refs: ["orchestration:deterministic@1"], identity_refs: ["identity:worker@1"], budget_profile_refs: ["budget:bounded@1"], gate_refs: ["gate:contracts@1", "gate:security@1"], evaluation_profile_refs: ["evaluation:required@1", "evaluation:quality@1"] },
    mandatory_gate_refs: ["gate:contracts@1"], mandatory_evaluation_profile_refs: ["evaluation:required@1"],
    configuration_status: "registered",
  } as BuildSetupView;
  const valid = { ...setupInput(view), use_case: "Payments", owner_ref: "owner:payments" };
  it("starts with inherited CI and evaluation requirements while requiring a real use case and owner", () => {
    expect(setupInput(view).required_gate_refs).toEqual(["gate:contracts@1"]);
    expect(setupInput(view).evaluation_profile_refs).toEqual(["evaluation:required@1"]);
    expect(buildSetupError(setupInput(view), view, 0)).toContain("owner");
    expect(buildSetupError(valid, view, 0)).toBe("");
  });
  it("rejects unsupported delivery choices, ownership injection, stale versions and removed inherited requirements", () => {
    for (const patch of [
      { runtime_ref: "runtime:unsupported" }, { sdk_ref: "sdk:unreleased" },
      { orchestration_ref: "orchestration:unsupported" }, { identity_ref: "identity:unregistered" },
      { budget_profile_ref: "budget:unregistered" }, { expected_version: 9 },
      { control_profile_ref: "control:bypass@1" }, { required_gate_refs: [] },
      { evaluation_profile_refs: [] }, { required_gate_refs: ["gate:contracts@1", "gate:contracts@1"] },
    ]) expect(buildSetupError({ ...valid, ...patch }, view, 0)).toBeTruthy();
  });
  it("allows extra registered gates and evaluations without mutating the inherited source", () => {
    const source = JSON.stringify(view);
    expect(buildSetupError({ ...valid, required_gate_refs: [...valid.required_gate_refs, "gate:security@1"], evaluation_profile_refs: [...valid.evaluation_profile_refs, "evaluation:quality@1"] }, view, 0)).toBe("");
    expect(JSON.stringify(view)).toBe(source);
  });
});
