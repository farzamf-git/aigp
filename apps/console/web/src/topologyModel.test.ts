import { describe, expect, it } from "vitest";
import type { AgenticSystem } from "./api";
import { addCapabilityBinding, connectTopology, topologyNodeId as id } from "./topologyModel";
const system = { application_ref: "app:a", system_ref: "system:a", control_profile_ref: "control:a", control_profile_digest: "sha256:a", entry_boundaries: ["entry:a"], agents: [
  { agent_ref: "agent:a", capability_refs: ["tool:lookup"] }, { agent_ref: "agent:b", capability_refs: [] },
], edges: [] } as unknown as AgenticSystem;
describe("topology authority and source mapping", () => {
  it("writes routed connections to the actual SystemEdge shape without mutating controls or its source", () => {
    const original = JSON.stringify(system), result = connectTopology(system, id("boundary", "entry:a"), id("agent", "agent:a"), "edge:a");
    expect(result.error).toBe("");
    expect(result.value?.edges[0]).toMatchObject({ edge_ref: "edge:a", source_ref: "entry:a", target_ref: "agent:a", authorization_action: "", max_iterations: null });
    expect(result.value?.control_profile_digest).toBe(system.control_profile_digest);
    expect(JSON.stringify(system)).toBe(original);
  });
  it("maps tool connections to capability_refs without inventing execution nodes", () => {
    const result = connectTopology(system, id("agent", "agent:b"), id("capability", "tool:lookup"), "edge:unused");
    expect(result.value?.agents[1].capability_refs).toEqual(["tool:lookup"]);
    expect(result.value?.edges).toEqual([]);
    expect(connectTopology(system, id("agent", "agent:a"), id("capability", "tool:lookup"), "edge:a").error).toContain("already");
  });
  it("rejects attempts to modify inherited gateway routing, unresolved nodes, duplicate routes and unbounded self routes", () => {
    const connected = connectTopology(system, id("boundary", "entry:a"), id("agent", "agent:a"), "edge:a").value!;
    for (const [from, to] of [
      [id("gateway", "control:a"), id("agent", "agent:a")], [id("agent", "agent:a"), id("gateway", "control:a")],
      [id("agent", "missing"), id("agent", "agent:a")], [id("agent", "agent:a"), id("agent", "agent:a")],
      [id("boundary", "entry:a"), id("agent", "agent:a")],
    ]) expect(connectTopology(connected, from, to, "edge:b").error).toBeTruthy();
  });
  it("requires an actual selected agent and one registered capability reference", () => {
    expect(addCapabilityBinding(system, "agent:missing", "tool:b").error).toBeTruthy();
    expect(addCapabilityBinding(system, "agent:b", "\n").error).toBeTruthy();
    const result = addCapabilityBinding(system, "agent:b", "tool:new");
    expect(result.value?.agents[1].capability_refs).toEqual(["tool:new"]);
    expect(result.value?.agents[0]).toEqual(system.agents[0]);
  });
});
