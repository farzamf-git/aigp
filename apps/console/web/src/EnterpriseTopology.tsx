import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Box, Button, FormField, Input, Select, SpaceBetween } from "@cloudscape-design/components";
import {
  Background, Controls, Handle, Position, ReactFlow, useNodesInitialized, useNodesState,
  useReactFlow, type Edge, type Node, type NodeProps, type Connection,
} from "@xyflow/react";
import type { AgenticSystem } from "./api";
import { addCapabilityBinding, connectTopology, topologyNodeId, type TopologyNodeKind } from "./topologyModel";

type TopologyData = { label: string; ref: string; kind: TopologyNodeKind; caption: string; locked: boolean; connectable: boolean };
type TopologyNode = Node<TopologyData, "enterprise">;
function EnterpriseNode({ data, selected }: NodeProps<TopologyNode>) {
  return <div className={`enterprise-flow-node ${selected ? "selected" : ""}`} data-kind={data.kind}>
    {data.kind !== "gateway" && <Handle type="target" position={Position.Left} isConnectable={data.connectable} isConnectableStart={data.connectable} isConnectableEnd={data.connectable} />}
    <div className="enterprise-flow-node-kind">{data.kind === "capability" ? "Tool / capability" : data.kind === "boundary" ? "Entry boundary" : data.kind === "gateway" ? "Shared gateway" : "Agent"}{data.locked && <span>Inherited</span>}</div>
    <strong>{data.label}</strong><small>{data.caption}</small>
    {data.kind !== "capability" && <Handle type="source" position={Position.Right} isConnectable={data.kind !== "gateway" && data.connectable} isConnectableStart={data.kind !== "gateway" && data.connectable} isConnectableEnd={data.kind !== "gateway" && data.connectable} />}
  </div>;
}
const nodeTypes = { enterprise: EnterpriseNode };
function InitialFit({ fitKey }: { fitKey: string }) {
  const initialized = useNodesInitialized(), { fitView, viewportInitialized } = useReactFlow();
  const fitted = useRef("");
  useEffect(() => {
    if (!initialized || !viewportInitialized || fitted.current === fitKey) return;
    const frame = requestAnimationFrame(() => { fitted.current = fitKey; void fitView({ padding: .14, minZoom: .2, maxZoom: 1 }); });
    return () => cancelAnimationFrame(frame);
  }, [initialized, viewportInitialized, fitKey, fitView]);
  return null;
}

export function EnterpriseTopology({ system, inheritedGatewayRefs, disabled, selectedAgentRef, selectedEdgeRef, onChange, onSelectAgent, onSelectEdge, onSelectBoundary }: {
  system: AgenticSystem; disabled: boolean; selectedAgentRef?: string; selectedEdgeRef?: string;
  inheritedGatewayRefs: string[];
  onChange: (system: AgenticSystem) => void; onSelectAgent: (ref: string) => void; onSelectEdge: (ref: string) => void; onSelectBoundary: () => void;
}) {
  const [notice, setNotice] = useState(""), [palette, setPalette] = useState("agent"), [reference, setReference] = useState("");
  const host = useRef<HTMLDivElement>(null), [vertical, setVertical] = useState(false);
  useLayoutEffect(() => {
    if (!host.current) return;
    const element = host.current, measure = () => setVertical(element.getBoundingClientRect().width < 800);
    measure();
    let frame = 0;
    const observer = new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(measure); }); observer.observe(element);
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, []);
  const [bindingAgent, setBindingAgent] = useState("");
  const agentRef = system.agents.some(item => item.agent_ref === bindingAgent) ? bindingAgent : selectedAgentRef ?? system.agents[0]?.agent_ref ?? "";
  const graph = useMemo(() => {
    const nodes: TopologyNode[] = [], edges: Edge[] = [];
    const node = (kind: TopologyNodeKind, ref: string, x: number, y: number, caption: string) => ({
      id: topologyNodeId(kind, ref), type: "enterprise" as const, position: { x, y },
      selected: kind === "agent" && ref === selectedAgentRef,
      data: { label: ref, ref, kind, caption, locked: kind === "gateway", connectable: !disabled },
    });
    const gatewayRef = inheritedGatewayRefs[0] ?? "gateway:adopter-configuration-required";
    nodes.push({
      ...node("gateway", gatewayRef, 0, 0, inheritedGatewayRefs.length ? `${inheritedGatewayRefs.length} configured binding${inheritedGatewayRefs.length > 1 ? "s" : ""} · provider health is separate` : "Adopter gateway configuration required · no provisioned endpoint asserted"),
      data: { label: inheritedGatewayRefs.length ? gatewayRef : "Gateway configuration required", ref: gatewayRef, kind: "gateway", caption: inheritedGatewayRefs.length ? `${inheritedGatewayRefs.length} configured binding${inheritedGatewayRefs.length > 1 ? "s" : ""} · provider health is separate` : "Adopter gateway configuration required · no provisioned endpoint asserted", locked: true, connectable: false },
    });
    system.entry_boundaries.forEach((ref, index) => {
      nodes.push(node("boundary", ref, 0, 130 + index * 130, "Caller entry · contracts on outgoing routes"));
      edges.push({ id: `inherited:${ref}`, source: topologyNodeId("gateway", gatewayRef), target: topologyNodeId("boundary", ref), label: "Inherited integration", style: { stroke: "#6741ae", strokeDasharray: "5 4" }, focusable: false });
    });
    system.agents.forEach((agent, index) => nodes.push(node("agent", agent.agent_ref, 320 + Math.floor(index / 3) * 290, 130 + (index % 3) * 150, `${agent.capability_refs.length} capability bindings · ${agent.runtime_requirement_ref || "Runtime required"}`)));
    const capabilities = [...new Set(system.agents.flatMap(item => item.capability_refs))];
    const capabilityX = 640 + Math.max(0, Math.floor((system.agents.length - 1) / 3)) * 290;
    capabilities.forEach((ref, index) => nodes.push(node("capability", ref, capabilityX, 80 + index * 140, "Manifest capability reference · resolve through registered adapter")));
    system.agents.forEach(agent => agent.capability_refs.forEach(ref => edges.push({
      id: `capability:${agent.agent_ref}:${ref}`, source: topologyNodeId("agent", agent.agent_ref), target: topologyNodeId("capability", ref), label: "Capability binding", style: { stroke: "#006b70", strokeDasharray: "4 3" },
    })));
    const kind = (ref: string) => system.agents.some(item => item.agent_ref === ref) ? "agent" : "boundary";
    system.edges.forEach(edge => edges.push({
      id: edge.edge_ref, source: topologyNodeId(kind(edge.source_ref), edge.source_ref), target: topologyNodeId(kind(edge.target_ref), edge.target_ref),
      label: edge.operation || "Configure operation + contracts", selected: edge.edge_ref === selectedEdgeRef,
      markerEnd: { type: "arrowclosed" }, style: { stroke: "#0972d3", strokeWidth: 1.7 },
    }));
    if (vertical) nodes.forEach((item, index) => { item.position = { x: 0, y: index * 135 }; });
    return { nodes, edges };
  }, [system, inheritedGatewayRefs, disabled, selectedAgentRef, selectedEdgeRef, vertical]);
  const [nodes, setNodes, onNodesChange] = useNodesState<TopologyNode>([]);
  const layout = useRef(vertical);
  useEffect(() => {
    const changedLayout = layout.current !== vertical;
    layout.current = vertical;
    setNodes(current => {
      let nextVerticalY = Math.max(0, ...current.map(item => item.position.y + (item.measured?.height ?? 135))) + 32;
      return graph.nodes.map(next => {
        const previous = current.find(item => item.id === next.id);
        if (previous) return { ...previous, ...next, position: changedLayout ? next.position : previous.position, measured: previous.measured };
        if (vertical && !changedLayout && current.length) {
          // Existing capability positions stay stable when an agent is inserted before them.
          // Place each new node in a free row instead of covering an existing node's ports.
          const placed = { ...next, position: { x: 0, y: nextVerticalY } };
          nextVerticalY += 167;
          return placed;
        }
        return next;
      });
    });
  }, [graph.nodes, setNodes, vertical]);
  useEffect(() => { setReference(""); setNotice(""); setBindingAgent(""); }, [system.system_ref]);
  function connect(connection: Connection) {
    if (disabled || !connection.source || !connection.target) return;
    const edgeRef = `edge:${crypto.randomUUID()}`, result = connectTopology(system, connection.source, connection.target, edgeRef);
    setNotice(result.error);
    if (result.value) {
      onChange(result.value);
      if (result.value.edges.length > system.edges.length) { onSelectEdge(edgeRef); setNotice("Route added to your local draft. Configure its operation, authority and contracts before saving and validating."); }
      else setNotice("Capability binding added to your local draft. Save and validate its registered implementation before CI.");
    }
  }
  function add() {
    if (disabled) return;
    if (palette === "capability") {
      const result = addCapabilityBinding(system, agentRef, reference); setNotice(result.error);
      if (result.value) { onChange(result.value); setReference(""); onSelectAgent(agentRef); }
      return;
    }
    const ref = reference.trim() || `${palette === "agent" ? "agent" : "entry"}:${crypto.randomUUID()}`;
    if (system.agents.some(item => item.agent_ref === ref) || system.entry_boundaries.includes(ref)) { setNotice("This reference is already used by an agent or entry boundary."); return; }
    if (ref.length > 512 || /[\r\n]/.test(ref)) { setNotice("Enter one reference, up to 512 characters."); return; }
    if (palette === "boundary") { onChange({ ...system, entry_boundaries: [...system.entry_boundaries, ref] }); onSelectBoundary(); }
    else { onChange({ ...system, agents: [...system.agents, {
      agent_ref: ref, capability_refs: [], context_profile_ref: "", identity_requirement_ref: "", inference_requirement_ref: "",
      input_contract_ref: "", memory_profile_ref: null, output_contract_ref: "", prompt_bundle_ref: "", registry_manifest_ref: "", runtime_requirement_ref: "",
    }] }); onSelectAgent(ref); }
    setReference(""); setNotice("Node added to your local draft. Complete its required bindings before saving and validating.");
  }
  return <SpaceBetween size="m">
    <div className="topology-palette">
      <FormField label="Add to topology"><Select ariaLabel="Add to topology" disabled={disabled} selectedOption={{ value: palette, label: palette === "agent" ? "Agent" : palette === "boundary" ? "Entry boundary" : "Tool / capability binding" }} options={[{ value: "agent", label: "Agent" }, { value: "boundary", label: "Entry boundary" }, { value: "capability", label: "Tool / capability binding" }]} onChange={({ detail }) => { setPalette(detail.selectedOption.value!); setReference(""); }} /></FormField>
      <FormField label={palette === "capability" ? "Registered tool / capability reference" : "Node reference"}><Input ariaLabel={palette === "capability" ? "Registered tool / capability reference" : "Node reference"} value={reference} disabled={disabled} placeholder={palette === "capability" ? "Enter the adopter's registered reference" : "Optional · generate a unique reference"} onChange={({ detail }) => setReference(detail.value)} /></FormField>
      {palette === "capability" && <FormField label="Bind to agent"><Select ariaLabel="Bind to agent" selectedOption={agentRef ? { value: agentRef, label: agentRef } : null} disabled={disabled || !system.agents.length} options={system.agents.map(item => ({ value: item.agent_ref, label: item.agent_ref }))} onChange={({ detail }) => setBindingAgent(detail.selectedOption.value!)} /></FormField>}
      <Button iconName="add-plus" disabled={disabled || palette === "capability" && (!reference.trim() || !agentRef)} onClick={add}>Add {palette === "capability" ? "binding" : palette === "boundary" ? "boundary" : "agent"} to topology</Button>
    </div>
    {!!notice && <Alert type="info">{notice}</Alert>}
    <div className="topology enterprise-topology" ref={host} style={vertical ? { height: Math.max(430, graph.nodes.length * 135 + 100) } : undefined}><ReactFlow<TopologyNode> nodeTypes={nodeTypes} nodes={nodes} onNodesChange={onNodesChange} edges={graph.edges} nodesDraggable={!disabled} nodesConnectable={!disabled} edgesReconnectable={false} onConnect={connect} onNodeClick={(event, node) => {
      // Completing a tapped connection opens its editor; its bubbling handle click
      // must not immediately replace that selection with the destination agent.
      if (event.target instanceof Element && event.target.closest(".react-flow__handle")) return;
      if (node.data.kind === "agent") onSelectAgent(node.data.ref);
      else if (node.data.kind === "boundary") onSelectBoundary();
      else if (node.data.kind === "gateway") setNotice("Shared gateway is inherited from Control. Routing, authorization and telemetry are configured by your enterprise administrator.");
      else { const owner = system.agents.find(item => item.capability_refs.includes(node.data.ref)); if (owner) onSelectAgent(owner.agent_ref); }
    }} onEdgeClick={(_, edge) => { if (system.edges.some(item => item.edge_ref === edge.id)) onSelectEdge(edge.id); }}>
      <InitialFit fitKey={`${system.system_ref}:${vertical}`} /><Background /><Controls position="top-right" showInteractive={false} />
    </ReactFlow></div>
    <div className="topology-legend"><span><i data-kind="boundary" />Entry boundary</span><span><i data-kind="agent" />Agent</span><span><i data-kind="capability" />Tool / capability binding</span><span><i data-kind="connection" />Authorized route</span><span><i data-kind="inherited" />Inherited gateway</span></div>
    <Box color="text-body-secondary">Drag nodes to arrange the workspace. Connect handles to add a route or bind an existing capability. The manifest below records every workload change; the shared gateway remains inherited. Layout positions are local to this view.</Box>
  </SpaceBetween>;
}
