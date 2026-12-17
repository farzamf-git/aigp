# agentic-orchestration

Framework-neutral orchestration definitions, governance, validation, execution
adapters, and content-free evidence for agentic systems.

## What it does

- Defines a versioned `OrchestrationPlan` with typed steps, dependencies,
  deterministic joins, contracts, context whitelists, authorization actions,
  targets, bounded loops, dynamic-expansion manifests, acceptance criteria, and
  independent terminal verification.
- Defines a reusable `ExecutionLimits` envelope for iterations, node
  invocations, handoffs, elapsed time, retries, tool calls, tokens, cost, and
  no-progress detection. Structural limits are enforced here; owning capabilities
  supply cumulative usage.
- Defines payload-safe `CoordinationEnvelope` messages, canonical graph
  manifests/digests, durable execution bindings, deterministic Mermaid exports,
  and semantic graph diffs.
- Operationalizes all 14 MAST failure modes as stable evaluation and
  certification identifiers. MAST is a taxonomy, not an execution engine.
- Validates topology, checker independence, dynamic target boundaries, and
  production metadata before execution.
- Enforces externally owned controls at every step boundary in a fixed order:
  Identity, Contracts, Policies, Registry, FinOps, Caching, Durable,
  Observability, Evaluation, and Health.
- Provides local sequential, planned, and dependency-wave engines for tests and
  lightweight adoption.
- Provides a dependency-free Strands adapter boundary so Strands remains the
  scheduler while AIGP remains the governance authority.
- Emits payload-free delegation, iteration, execution-limit, verification,
  termination, dispatch, and normalized failure evidence.

AIGP does **not** implement identity, Cedar policy, contracts, target
registration, durability, telemetry storage, budgets, caching, evaluation, or
health. It requires adapters to those owning AIGP packages and invokes them
at the correct boundaries.

## Package structure

```text
agentic_harness.execution.orchestration/
├── definitions/     steps, plans, graphs, dependencies, outcomes, context
├── governance/      common step-boundary enforcement and execution limits
├── validation/      topology and production metadata validation
├── engines/
│   ├── local/       sequential, planned, and parallel reference engines
│   └── strands/     host-owned Strands runtime adapter boundary
├── dispatch/        deterministic typed-operation dispatch
├── evidence/        safe events, failure classes, and MAST taxonomy
├── inspection/      canonical graph manifests, Mermaid rendering, and diffs
├── integrations/    narrow ports for other AIGP capabilities
└── profiles/        standalone and fail-closed production compositions
```

The former flat modules (`models`, `executor`, `parallel`, and `ports`) remain
compatibility re-exports. New consumers should import from the ownership
packages or the curated package root.

## Adoption

Lightweight consumers can continue using a graph directly:

```python
await SequentialExecutor(graph, runner).run()
```

Production consumers define a versioned plan and supply adapters to the owning
capabilities:

```python
profile = ProductionProfile(
    (
        identity_control,
        contracts_control,
        policies_control,
        registry_control,
        finops_control,
        caching_control,
        durable_control,
        observability_control,
        evaluation_control,
        health_control,
    )
)

await SequentialExecutor(
    plan,
    runner,
    profile=profile,
    usage_provider=current_finops_and_runtime_usage,
).run()
```

`ProductionProfile` fails before execution when a mandatory control is absent,
the plan is unversioned, a target is undeclared, a contract or authorization
action is missing, context is not explicitly whitelisted, a dependency cycle is
encoded, a required step cannot reach the terminal gate, a conditionally
skippable branch is not explicitly optional, a join or expansion is invalid, or
machine-readable acceptance and independent terminal verification are not
declared.

Consumers may adopt the capability at four levels:

1. definitions and validation only;
2. local reference engines for deterministic tests;
3. selected external controls through `OrchestrationControl`;
4. the complete fail-closed `ProductionProfile`.

The graph contract does not change when the consumer replaces Strands,
CloudWatch, Temporal, or another concrete provider. Provider-specific adapters
translate the stable AIGP contract at the boundary.

## Consumer adoption

`src/example_application/agentic/agents/phase_graph.py` owns the business-specific
`EXAMPLE_ORCHESTRATION_PLAN`. It declares the five phases, their dependencies,
contract references, authority actions, context fields, target references, and
the independent quality terminal gate. The supervisor passes that plan to the
local reference engines. Durable and Temporal continue deriving checkpoint
order from the same graph.

The Consumer application still owns phase work and business decisions. The
platform owns only the reusable orchestration contract and enforcement points.

Reusable adapter evidence is certified with
`agentic_harness_testing.orchestration.certify_orchestration_evidence`. The
testing package also exposes a complete, payload-free MAST fault catalog so a
consumer can add application-specific failure injection without copying the
taxonomy.

Local and provider-live proof boundaries are documented in
[CERTIFICATION.md](./CERTIFICATION.md).
