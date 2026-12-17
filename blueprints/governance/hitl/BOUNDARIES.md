# Boundaries

Owned here:

- review states, sources, commands, decisions, events, leases and transitions;
- authorized queue query semantics and deterministic ordering;
- atomic lifecycle/decision commit plans and event sequencing;
- resumable SSE cursor/framing/heartbeat/reconnect adapters;
- repository/resume ports and stable errors, including provider-neutral
  structural contracts for durable release and expiry outboxes;
- optional bounded lifecycle evidence over generic Contracts protocols.

Owned by identity/policy modules:

- authentication, OIDC validation, AVP/Cedar decisions, assignment,
  separation-of-duties policy, and audit delivery. The host supplies
  resource-aware authorization evidence and separately labelled local-control
  evidence.

Owned by observability:

- tracer/exporter setup, structured logs, metric instruments and dashboards.

Observability is not a package dependency. The host may inject a
`TelemetrySink` and opaque `SafeReference` values. Those side effects run only
after successful transitions and cannot authorize or mutate a review.

Owned by the host:

- concrete FastAPI routes, DynamoDB SDK calls, business records, decision
  policy, documents, and external side effects. A product may expose a narrow
  review-only ASGI app while retaining compatibility routes elsewhere.
- application-specific image preparation mappings, including the concrete ADOT
  layer ARN and download/extraction context selected for the HITL API image.

Owned by Durable:

- Temporal/Step Functions workflow state, retries, task/callback tokens,
  timeouts, compensation, and the concrete `ReviewResumeAdapter` that translates
  `ReviewResumePort` input into a digest-bound command without importing HITL.
  The host injects the real CAS or workflow signal/update transport.

Owned by AgentCore Harness/Orchestration adapters:

- managed agent-loop execution and inline-function request/result transport.
  The provider's `toolUseId` is an opaque correlation value; HITL still owns
  review semantics and the host still owns the decision repository.
- Step Functions `InvokeHarness` request/response execution. Long human waits
  remain in Durable callback or Temporal adapters.

Owned by Config:

- configuration loading, environment inheritance, secret/resource resolution,
  typed settings contracts, and consumer-specific values. The historical
  `agentic_harness.governance.hitl.config` path is a compatibility export only.

Owned by Registry/Gateway:

- target discovery, authenticated network ingress/egress, routing, throttling,
  and target policy enforcement. HITL streaming helpers are not a gateway.
  The Policies capability may require a correlated prior approval in a Dogwood
  policy session, but does not store or synthesize the human decision.

AIGP capability must never import `app`, boto3, FastAPI, Temporal, consumer
schemas, or deployment resource names.

## Certification ownership

HITL certifies its pure state machine, deterministic decision plans, SSE
framing, and invocation of authorization, telemetry, and resume ports. It does
not certify the concrete identity provider, policy engine, database, API
transport, or durable workflow implementation.

A focused provider canary may certify those concrete review boundaries with
run-scoped synthetic prerequisites, but it must label its scope
`focused_boundary` and leave `application_journey_proven` false. The adopting
application owns the separate `full_application_journey` proof using real
application input, state, durable resume, and terminal outcome. Reusable HITL
evidence must never promote focused boundary success into a product-journey
claim. The full claim must arrive as one causally bound typed envelope; the
testing adopter may validate that envelope but must not assemble it from
unrelated probe statuses.
