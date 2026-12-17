# Architecture

## Responsibility

`agentic-orchestration` defines, validates, governs, and evidences a workflow
independently of the framework that schedules it.

```text
Consumer business plan
        │
        ▼
definitions ──▶ validation ──▶ governance/profile
                                    │
                    ┌───────────────┴───────────────┐
                    ▼                               ▼
             local reference engines       Strands adapter
                    │                               │
                    └───────────────┬───────────────┘
                                    ▼
                              host StepRunner
                                    │
          Identity / Contracts / Policies / Registry / FinOps / Gateway
          Caching / Durable / Observability / Evaluation / Health
```

The arrows to other AIGP packages are calls through injected ports. There
are no imports of those concrete packages.

## Ownership map

| Package | Ownership |
| --- | --- |
| `definitions` | Immutable nodes, joins, limits, coordination, verification, expansion, versioned plan, opaque context, durable bindings, outcomes |
| `validation` | Dependency cycles, terminal paths, joins, expansion manifests, checker independence, target allowlists, production metadata |
| `governance` | Uniform before/after/failure boundary and structural execution-limit accounting |
| `profiles` | Standalone composition and complete fail-closed production composition |
| `integrations` | `OrchestrationControl` port and callable adapter |
| `engines/local` | Reference scheduling for local execution and tests |
| `engines/strands` | Adapter contract around a host-installed Strands scheduler |
| `dispatch` | Exact typed-operation selection; never invocation or authorization |
| `evidence` | Content-free events, stable failure classes, and all 14 MAST modes |
| `inspection` | Canonical manifest/digest, Mermaid rendering, and semantic graph diffs |

## Definition-time enforcement

The strict validator requires:

1. unique step identifiers and known dependencies;
2. no cyclic dependency edges—repetition must use a bounded `LoopPolicy`;
3. one explicit production terminal verification node;
4. every required node to lead to that terminal, with conditionally skippable
   side-effect branches explicitly marked optional;
5. an immutable plan name and version;
6. role, condition, operation, input/output contract, authorization action, and
   context whitelist on every production step;
7. a declared and allowlisted target for every non-terminal step;
8. deterministic joins and bounded dynamic-expansion manifests;
9. acceptance criteria, distinct maker/checker roles, and independent identity
   and authority on the terminal step.

These checks run before an execution adapter dispatches work.

## Runtime enforcement

Each engine crosses the same `GovernedExecution` boundary:

```text
step selected
    │
    ├─ structural and externally supplied usage-limit check
    ├─ compatibility authorizer, when supplied
    ├─ profile.before_step
    │    identity → contracts → policies → registry → finops → caching
    │    → durable → observability → evaluation → health
    ├─ payload-free "started" evidence
    ├─ StepRunner.run_step
    ├─ profile.after_step
    └─ payload-free completion or normalized failure evidence
```

The profile invokes adapters; each owning capability decides what its hook
means. For example, Policies authorizes, Contracts validates, FinOps reserves,
Durable checkpoints, and Observability exports. Orchestration does not
reimplement those mechanisms.

`ExecutionLimitGuard` directly counts iterations, node invocations, target
handoffs, no-progress streaks, and elapsed time. `ExecutionUsageProvider`
projects cumulative retries, tool calls, tokens, and cost from the owning
capabilities. Crossing either class of limit prevents the next dispatch and emits
content-free evidence.

## Durable and AgentCore boundary

```text
logical task / conversation
        │
        ├── AgentCore policy_session_ref
        │      action sequence, count, sum, and time-window authorization
        │
        └── Temporal workflow history
               checkpoint, retry, timer, signal/update, replay, compensation
                       │
                       └── ExecutionBinding
                           graph digest + contract bundle + authority version
                           + adapter version + worker build + policy session
```

The AgentCore policy session is authorization history, not a workflow
checkpoint. AgentCore Runtime is hosting and invocation lifecycle, not durable
workflow history.

## Engines

Local engines are deterministic references:

- `SequentialExecutor` follows declaration order and always defers the terminal
  gate to the end.
- `PlannedExecutor` treats the planner as untrusted, enforces dependencies and
  preconditions, bounds iterations, prevents repeats, and falls back
  deterministically.
- `ParallelGraphExecutor` authorizes a complete ready wave before fan-out.

`StrandsExecutionAdapter` does not import Strands. The host translates the plan
to the installed Strands Graph, Workflow, or Swarm API and must call the supplied
governed node invoker. The adapter rejects unknown/repeated nodes, inconsistent
completion evidence, and completion before terminal verification.

Every framework adapter is certified against the same outcome/evidence contract
with `agentic_harness_testing.orchestration`. An application can therefore
replace its scheduler without replacing graph definitions, controls, evidence,
or adoption tests.

## Compatibility

Existing imports remain:

```python
from agentic_harness.execution.orchestration import PhaseGraph, SequentialExecutor, Step
```

The clearer ownership imports are preferred for new code.
