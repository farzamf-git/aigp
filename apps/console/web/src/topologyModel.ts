import type { AgenticSystem, SystemEdge } from "./api";

export type TopologyNodeKind = "agent" | "boundary" | "capability" | "gateway";
export const topologyNodeId = (kind: TopologyNodeKind, ref: string) => `${kind}/${ref}`;

/** Tool bindings live on AgentBinding.capability_refs; execution routes live on SystemEdge. */
export function connectTopology(system: AgenticSystem, source: string, target: string, edgeRef: string): { value?: AgenticSystem; error: string } {
  const decode = (id: string) => {
    const slash = id.indexOf("/");
    return { kind: id.slice(0, slash), ref: id.slice(slash + 1) };
  };
  const from = decode(source), to = decode(target);
  const agent = system.agents.find(item => item.agent_ref === from.ref && from.kind === "agent");
  if (from.kind === "gateway" || to.kind === "gateway") return { error: "Gateway routing is inherited. Configure its enterprise bindings in Control." };
  if (to.kind === "capability" && agent) {
    if (!system.agents.some(item => item.capability_refs.includes(to.ref))) return { error: "Select a capability already present in this system, or add its registered reference first." };
    if (agent.capability_refs.includes(to.ref)) return { error: "This agent already binds this capability." };
    return { value: { ...system, agents: system.agents.map(item => item === agent ? { ...item, capability_refs: [...item.capability_refs, to.ref] } : item) }, error: "" };
  }
  const valid = (node: typeof from) => node.kind === "agent"
    ? system.agents.some(item => item.agent_ref === node.ref)
    : node.kind === "boundary" && system.entry_boundaries.includes(node.ref);
  if (!valid(from) || !valid(to)) return { error: "Execution routes connect agents and entry boundaries. Tool access is an agent capability binding." };
  if (source === target) return { error: "Configure bounded iteration through the connection editor; a new self route needs explicit limits." };
  if (system.edges.some(item => item.source_ref === from.ref && item.target_ref === to.ref)) return { error: "A route between these nodes already exists. Select it to configure its operation and contracts." };
  const edge: SystemEdge = {
    edge_ref: edgeRef, source_ref: from.ref, target_ref: to.ref,
    operation: "", authorization_action: "", input_contract_ref: "", output_contract_ref: "",
    context_fields: [], max_iterations: null, termination_condition_ref: null, verifier_agent_ref: null,
  };
  return { value: { ...system, edges: [...system.edges, edge] }, error: "" };
}

export function addCapabilityBinding(system: AgenticSystem, agentRef: string, ref: string): { value?: AgenticSystem; error: string } {
  const normalized = ref.trim(), agent = system.agents.find(item => item.agent_ref === agentRef);
  if (!agent) return { error: "Select an agent before adding its tool or capability binding." };
  if (!normalized || normalized.length > 512 || /[\r\n]/.test(normalized)) return { error: "Enter one registered capability or tool reference, up to 512 characters." };
  if (agent.capability_refs.includes(normalized)) return { error: "This agent already binds this capability." };
  return { value: { ...system, agents: system.agents.map(item => item === agent ? { ...item, capability_refs: [...item.capability_refs, normalized] } : item) }, error: "" };
}
