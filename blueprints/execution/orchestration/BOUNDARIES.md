# Boundaries

## Owned here

- Framework-neutral graph, step, loop, join, expansion, plan, coordination,
  execution-limit, context, binding, and outcome definitions.
- Structural, checker-independence, target-boundary, and production-plan
  validation.
- Uniform invocation of external controls before and after every step.
- Structural iteration/node/handoff/elapsed accounting and consumption of
  cumulative usage supplied by owning controls.
- Local reference scheduling and a Strands adapter contract.
- Deterministic declared-intent dispatch.
- Canonical manifests/digests, graph diffs, Mermaid exports, content-free
  orchestration evidence, normalized failure classes, and MAST identifiers.
- Reusable adapter and MAST conformance helpers in `aigp-agentic-harness-testing`.

## Owned elsewhere

| Concern | Owner |
| --- | --- |
| User, agent, workload, and delegated identity | `agentic-identity` |
| Cedar and temporal authorization policy | `agentic-policies` |
| API, MCP, tool, A2A, context, input, and output schemas | `agentic-contracts` |
| Target publication and discovery | `agentic-registry` |
| Ambiguous target/model selection and failover | `agentic-routing` |
| Checkpoints, retries, replay, and Temporal | `agentic-durable` |
| Trace/log/metric export and storage | `agentic-observability` |
| Cost estimation, reservation, and reconciliation | `agentic-finops` |
| TPM/RPM enforcement and authenticated network boundary | `agentic-gateway` |
| Cache policy and cache backends | `agentic-cache` |
| Quality evaluation and release gates | `agentic-evaluation` |
| Liveness, readiness, and fleet health | `agentic-health` |
| Runtime hosting and transport | AgentCore Runtime/Gateway capabilities |
| Business phases and decisions | Consuming application |

## Non-goals

- No custom replacement for Strands Graph, Workflow, or Swarm.
- No persistence store or retry scheduler.
- No duplicate FinOps, Gateway rate-limit, Temporal retry, or AgentCore policy
  engine. Orchestration consumes their decisions and usage.
- No identity token parsing, Cedar evaluation, schema registry, target registry,
  model router, cache backend, telemetry exporter, or health store.
- No Consumer-specific policy in the reusable package.

## Dependency rule

Concrete integrations point inward through `OrchestrationControl`; orchestration
never imports their implementations. This preserves standalone use while the
production profile can require the complete platform composition.

The `ExecutionUsageProvider` follows the same rule: FinOps, Gateway, inference,
and Durable Execution compose cumulative counters outside orchestration. The
orchestrator only compares that projection with the application-selected
`ExecutionLimits` and decides whether execution may continue.
