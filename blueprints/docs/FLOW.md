# AIGP flows

AIGP does not impose one application framework. It defines the
invariants and integration sequence that a FastAPI service, MCP server,
AgentCore Runtime, worker, or event consumer should compose.

## Adoption and composition flow

```text
Capability-owned config models
  agentic_harness.shared.identity.config / agentic_harness.shared.observability.config / ...
        |
        v
Consumer settings aggregation
  example_application.configs.settings (Consumer defaults, environment and deployment references)
        |
        v
agentic_harness composition core
  FULL_PROFILE -> HarnessApplication -> HarnessComposition
        |
        +--> exact capability-to-Consumer adapter bindings
        +--> progressive installed/configured/wired/tested/live evidence
        +--> typed IntegrationDefinition requirements and lazy adapters
        |
        v
Startup validation
  package availability + adapter coverage + adoption stage + required wiring
```

`agentic_harness.shared.config` supplies the common typed-model and loading
toolkit; it does not own the feature settings of Gateway, Identity,
Observability, Prompts, or the other capabilities. `agentic_harness`
composes ownership
metadata and adapters; it does not construct service clients or proxy capability
APIs.

Consumer selects `FULL_PROFILE` in `src/example_application/app/blueprints.py`. Its
`src/example_application/app/harness_composition.py` maps every selected capability to a real Consumer
module and registers the required Identity → Observability evidence bridge.
Other cross-capability seams can use the same typed integration registry without
creating direct provider imports in the consumer package.

This is a package-ownership and composition refactor only. The deployed
request path, AWS accounts and Regions, VPC boundaries, AgentCore Gateway and
Runtime topology, agents, tools, data stores, and delivery topology are
unchanged.

## Governed request flow

Before the request is accepted, startup has validated the selected profile,
Consumer adapter coverage, and all required typed integrations.

1. **Ingress and correlation.** API, MCP, or A2A traffic enters through the
   Gateway boundary. Identity establishes caller, tenant/security domain,
   agent/workload, authority, and session context from trusted verification.
   Observability creates or continues the W3C trace and binds a server-generated
   opaque journey. Caller-supplied identity evidence is discarded.
2. **Contract validation.** Contracts reject malformed or over-scoped inputs
   before they reach routing, tools, models, or persistent state.
3. **Authorization and policy.** Identity and policies decide whether this
   caller may perform the operation and whether target/user/agent TPM/RPM
   controls allow it. Denial ends the flow and is audited.
4. **Safe cache lookup.** Caching may avoid downstream work only after
   authorization. Keys include identity scope and contract, prompt, target, and
   policy versions as applicable. A hit never bypasses access control.
5. **Target resolution and selection.** Registry describes eligible targets;
   health removes unavailable or unsafe targets; routing selects a versioned
   physical target and owns retry, failover, failback, and degradation. Gateway
   remains transport and policy enforcement rather than becoming the selector.
   A native quota rejection retries only that target and cannot fail over into a
   different TPM/RPM bucket.
6. **Budget reservation.** FinOps reserves the expected model/tool/runtime cost
   after authorization and cache lookup, but before provider dispatch.
7. **Execution.** Runtime normalizes AgentCore context, checks only explicitly
   installed operational controls, and dispatches the already-selected
   AgentCore, Lambda, HTTPS-container, or local host. It does not discover,
   score, authorize, or reroute the target.
   Identity/journey/evidence adapters are consumer-composed rather than hidden
   in the host. Orchestration executes the domain graph.
   Durable execution checkpoints multi-step work; memory supplies explicitly
   authorized and bounded context. RAG retrieves citation-bearing evidence
   only after current identity and policy checks, then contributes that evidence
   to Context without constructing the prompt or final answer. Gateway transports remote calls. Native
   AgentCore asynchronous-task tracking keeps bounded Runtime work alive;
   the durable backend (Temporal or Step Functions) owns durable retry, wait,
   replay, and compensation.
   Target (plan EXE-2, EXE-9): retrieval is one Gateway tool rather than its
   own stage, every model, tool and A2A call goes through the shared Gateway in
   demo and prod, and the Step Functions backend is the durable backend with
   Temporal on the roadmap. See the
   [platform planes page](../../docs/platform-planes.html) and the
   [implementation plan](../../docs/ROADMAP.md).
8. **Safety and response validation.** Guardrails inspect the relevant input
   and output planes. Contracts validate the provider/tool response. A
   configured uncertain or high-risk outcome creates a HITL review task rather
   than silently continuing.
9. **Commit and learn.** Valid results are persisted. Eligible caches are
   written with bounded TTL and versioned scope. Memory publication follows its
   namespace, consent, curation, revision, and retention policies.
10. **Complete evidence.** Observability records the entire decision chain with
    purpose-separated references, FinOps reconciles actual usage, health
    receives operational evidence, and evaluation consumes the normalized
    trajectory. Unsampled identity/authorization audit remains independent of
    sampled diagnostic telemetry; CloudTrail separately records AWS API calls.

## Asynchronous consumer flow

```text
HTTP/MCP submit
  -> verify identity + create opaque journey + contract
  -> authorize + persist protected application reference
  -> runtime dispatch
  -> Trace A ends at asynchronous/durable boundary
  -> linked Trace B re-attests workload + revalidates authority
  -> orchestration phase graph + durable checkpoint per phase
  -> specialist agent / tool / model through governed invocation flow
  -> quality terminal gate or HITL pause
  -> linked reviewer trace + atomic decision
  -> linked resume trace + authorized response release
  -> result + evidence + usage + health + durable audit
  -> authorized status/result/SSE reads by journey
```

The consumer application owns the five business phases and their data. The
platform owns generic sequencing, durability, network boundaries, identity,
telemetry, safety, cost, health, and delivery mechanics.

The composition core remains outside the request path. Its execution scope
activates the already-wired Identity and Observability contexts around an
existing journey; it does not insert another network interceptor or replace
AgentCore-native identity, policy, Gateway, or Runtime behavior.

### Evidence emitted by the flow

```text
CloudWatch / AgentCore: linked traces, structured logs, bounded metrics
Identity audit:          unsampled allow/deny/delegation/review/release facts
CloudTrail:              AWS role/service API activity
External IdP (optional): provider authentication and conditional-access events
```

The local/no-external-IdP profile follows the same flow. Its trusted local,
API-key, or workload authenticator produces the normalized identity context;
only the provider-specific verification and provider-audit adapter changes.

## Delivery flow

```text
source
  -> native AWS CI jobs
  -> unit/contract/security checks
  -> evaluation gate
  -> immutable release candidate + evidence
  -> authorized CD promotion
  -> deployment/IAM convergence
     -> compile separated AIGP requirements + application role inventory
  -> health and smoke observation
  -> finalize or rollback
```

CI cannot create a promotable candidate without passing evaluation evidence.
CD consumes that candidate, verifies the detached release signature and exact
deployable digest set, rechecks authorization/policy, delegates AWS resource
changes to deployment/IAM, reads back proof that every approved digest was
applied, and uses health/observability/evaluation evidence during observation.
