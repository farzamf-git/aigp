# Execution domain

Execution packages perform or persist agent work: runtime hosting, inference,
orchestration, durable execution, memory, and caching.

They may consume shared and governance contracts. Network target discovery and
selection remain in the control plane, while deployment remains outside the
runtime import graph.

"Control plane" here is the SDK domain (`blueprints/control_plane`: Gateway, Registry, routing), not the target Control plane, which defines policy that Execution enforces at the Gateway. Target (plan EXE-9): Step Functions is the durable backend in both editions, behind this durable port, with Execute retry, cancel and drain; human review runs on the Execute persona. On `main` the Console has Retry and Cancel on Durable workflows and `POST /v1/execute/durable/drain` for AIGP hook-up flows; cancel and drain answer 409 `DURABLE_NOT_AVAILABLE_IN_PROFILE` unless the hardening mode is production. Temporal Cloud and self-run Temporal are roadmap options. See [the planes page](../../docs/platform-planes.html) and [the implementation plan](../../docs/ROADMAP.md).

The important ownership chain is:

```text
Orchestration  decides the next valid transition
      │
      ▼
Durable        persists, retries, suspends, resumes, and records it
      │
      ▼
Runtime        executes exactly one governed step
      │
      ▼
Inference / Gateway / tools / agents
```

These are composable capabilities rather than competing execution modes.
Applications may use the local Durable backend and a local Runtime adapter for
tests, or a production backend such as Temporal coordinating AgentCore Runtime.
Memory and cache remain independently owned stores and receive only typed,
authorized, idempotent integration calls.
