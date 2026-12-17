# Use-case onboarding (today's "application onboarding") and operational attachment

> The five personas on `main`: Owner (`console-identity-admin`), Control
> (`console-admin`), Build (`console-builder`), Execute (`console-operator`) and
> Super user (`console-superuser`). **Target (plan BLD-3, EXE-1, EXE-9,
> CON-2).** A use case joins through Build › Onboard a build and
> Execute › Deploy lifecycle, with a deterministic per-stage hook-up flow on
> Step Functions. Durable runs use a Step Functions backend on the durable
> port; Temporal Cloud and self-run Temporal stay roadmap options. See the
> [platform planes page](../../docs/platform-planes.html) and the
> [implementation plan](../../docs/ROADMAP.md). The rest of
> this page describes today's code.

AIGP owns enterprise control, allocation, approval, admission, service catalogs,
deployment coordination and scoped operational projections. An adopter owns its
business schemas, workflows, tools, infrastructure and provider integration.
No adopter package or business phase is imported by the platform.

An installed SDK is a library dependency of the adopter; it is not a separate
deployed service. The hosted platform and shared services expose governed APIs.
Installing the SDK does not allocate a scope, create an identity, admit traffic,
verify infrastructure or certify a release.

## Registration through activation

1. An authorized platform allocator chooses a trusted organizational allocation
   policy. AIGP creates the application/environment ownership binding. A
   self-chosen application ID, AWS tag, namespace name or identity claim is not
   an allocation or an authority grant.
2. A Builder drafts the application manifest in that exact scope. It declares
   capability needs, approved provider/runtime choices, identity roles,
   contracts, configuration, telemetry, budget, source and immutable artifacts.
   The effective configuration inherits enterprise controls and may narrow
   permitted settings; a spoke cannot remove universal controls.
3. The platform validates the manifest against the current catalog and
   enterprise policy. The compiler publishes a content-bound configuration and
   contract bundle. Validation reports missing provider integrations explicitly.
4. A planner reads current ownership, source, configuration, service allocations
   and provider state. It freezes a read set, exact effects, immutable asset
   references, dependency order, native targets, preconditions, postconditions,
   verification requirements and a compensating or recovery policy.
5. An Execute user (in production never the plan's preparer; in demo `separation_of_duties` is off and the approval records "off (demo)") reviews that plan and obtains a short-lived scoped execution
   grant. Approval does not grant arbitrary AWS access or permit applying a
   different payload. The worker rechecks current authority before each
   mutation and claims a target epoch before native dispatch.
6. Registered provider ports execute only allowlisted effects. Long-running
   operations persist their provider handle. A possibly accepted write with a
   lost response becomes reconciliation-required; it is never blindly replayed.
   Registration, a CI callback and a successful deployment receipt are different
   evidence sources.
7. Independent read-back checks exact resources, loaded configuration, granted
   identities, governed routes, contracts, CI/evaluation gates and telemetry.
   The application remains quarantined until the required checks pass.
8. An approved activation plan changes admission. Ingress, directly reachable
   backends and background work must enforce admission and current run authority;
   a Console badge is not an enforcement point.
9. Platform dashboards join authorized observations through ownership bindings,
   releases, configuration digests, execution/run IDs and evidence references.
   Retirement first drains ingress and work, proves required settlements and
   retention obligations, and removes only application-owned entries.

The lifecycle API lives under
`/v1/onboarding/applications/{application_ref}/environments/{environment}`.
Mutations use a closed versioned envelope, expected revision and
`Idempotency-Key`. The platform's generated API schema is the transport contract;
this guide does not add permissive free-form mutation fields.

## Information supplied by an adopter

| Area | Required declaration | Independent evidence or adapter responsibility |
| --- | --- | --- |
| Ownership | Allocated application/environment, organizational owner, use-case and allowed tenant boundary | Platform allocation and exact owner resolution; manifests cannot self-assign ownership |
| Source and release | Repository, immutable source revision/tree/lock/vendor provenance, coordinated installed SDK versions | Trusted build identity, immutable signed assets, scan and CI gate evidence |
| Identity | Human roles, workload roles, IdP/issuer/audience/trust-domain references, delegated run authority needs | Validate tokens/certificates, map subjects to current scoped grants, attest workload identity where required |
| Registry | Agent/tool/service descriptors, exact target and version references, compatibility and retirement dependencies | Registered-entry read-back and ownership receipts; absence of a record is not permission to recreate a shared service |
| Gateway | Approved routes, callable targets, interface contracts, authorization, policy and metering bindings | Native target/integration read-back and authorized call probes; owning an entry does not grant ownership of the shared gateway |
| Policy and guardrails | Capability/action/resource boundaries, data/context handling, approval and enforcement points | Current policy decisions at ingress, phase/tool effects and provider mutations; model output cannot grant authority |
| Contracts | Versioned input/output schemas, tool/API/MCP contracts, validators, error and idempotency semantics | Contract catalog compatibility plus producer and consumer boundary validation |
| Configuration and secrets | Values within inherited constraints; secret references, pinned versions and reference policy | Verified signed compiler output and actual host-loaded digest; secret material stays outside manifests and telemetry |
| Runtime and orchestration | Approved runtime/provider profile, orchestration plan, worker deployment/version, queues, immutable downstream targets | Native resource/image/configuration read-back, replay or pinning evidence, independently usable workers |
| Evaluation and CI | Mandatory inherited gates plus stricter use-case evaluations, datasets, thresholds and approvals | Trusted source-bound gate results; nomination cannot directly promote or execute |
| FinOps | Budget/allocation scope, rate/pricing references, admission policy and metering ownership | Stable physical-attempt and provider-consumption identities, complete usage measurements, settlement/reconciliation evidence |
| Observability | Required traces/metrics/logs/events, safe field schema, sampling, retention and correlation keys | Real exporters and independently received samples with scope, source, time, freshness and coverage |
| Human input | Review contract, independent decision/delivery/workflow/business projections, allowed actions and repair policy | Current domain disclosure authority and version-fenced actions; delivery acceptance is not business completion |
| Recovery and retirement | Idempotency, compensation limits, retained workers/keys/artifacts, drain and cleanup policies | Current target epoch and observed postimage before compensation; unknown inflight work or settlement blocks destructive cleanup |

Omitted capabilities must be explicitly unnecessary, unsupported or unavailable.
AIGP does not synthesize a provider integration, cost measurement, healthy worker
or zero backlog from a desired declaration.

## Extension registration

The Console startup factory is trusted deployment code, selected by
`AIGP_CONSOLE_ONBOARDING_FACTORY=module:function`. The function configures
registered planners, ownership/target resolvers, authority and provider effect
adapters on the lifecycle service. A browser cannot choose that module or add an
arbitrary provider operation.

Each `RegisteredEffect` binds its owner, adapter reference/version, allowed
actions and plan purposes, closed payload model, independent ownership
validator and target-identity resolver. Its implementation supplies `start`,
`poll`, `reconcile` and `read_back`. The effect's payload/artifact digest and
verification contract are frozen in the approved plan.

Provider completion returns a native operation receipt. Independent read-back
returns scoped, unexpired `VerificationRecord` values whose evidence bytes are
present in the immutable artifact inventory. Desired templates or a successful
callback cannot serve as that evidence.

Control manages platform control and trusted integrations; Build composes and
nominates; Execute approves, promotes, executes and retires, and reads authorized
operational evidence (the former observer and viewer groups are merged into it). Machine roles remain separate from human
roles and from the application run authority. Action-specific scope grants apply
on the server as well as in the UI.

## Temporal attachment

Temporal support is an optional adapter. It is not the platform's universal
execution engine. Target (plan EXE-9): the Executor's retry, cancel and drain
run on a Step Functions backend of the durable port; Temporal is a roadmap
option. Adopters may use another approved durable engine or no durable
workflow when their declared capability and enforcement contracts permit it.

The operations surface is `/v1/operations/temporal`. Every read requires the exact
allocated `application_ref` and canonical `environment`; narrower execution,
history, metadata, metrics, human-work and routing grants apply independently.
Temporal authorization requires the requested action on both the allocated
composite application/environment scope and the canonical environment scope.
That additional environment boundary is intentional; an application grant alone
does not authorize inspecting the durable-service environment. Existing static
adopters use their explicit registered application scope at that first boundary.
The public API accepts platform binding references rather than native endpoints,
credentials, namespace arguments or arbitrary Visibility/Query expressions.

The host factory
`AIGP_CONSOLE_TEMPORAL_FACTORY=module:function` configures the
`TemporalOperationsService`. Trusted allocation adapters register
`TemporalServiceBinding`, `TemporalNamespaceBinding` and `TemporalQueueBinding`;
trusted run-registration adapters publish `TemporalWorkflowView` only after
proving the exact native run and immutable execution snapshot. These are
host-only seams, not public write routes.

`ApprovedTemporalReadProvider` establishes a real mTLS connection. Its private
`ApprovedTemporalConnectionProfile` pins credential Secret ARNs and Version IDs,
server name, native namespace, approved workflow types and a verification
receipt. Profiles are bound to an allocated namespace; each namespace gets its
own approved connection identity. An optional trusted data converter handles
encrypted metadata. Credentials and native addresses are not public projections.

An optional `SafeMetadataProfile` declares an allowed Query name, result field
and closed safe state-code set. Without it, metadata is not connected. No raw
Query result or arbitrary adopter object reaches the Console or helper.

### Exact-run SDK contracts

The installed runtime SDK exposes the optional
`execution.durable.temporal.attachments` extension:

- `TemporalExecutionSnapshot` binds compiled controls/configuration/contracts,
  release/source/SDK provenance, approved namespace/queue, native worker
  deployment name and build/image,
  versioning behavior, downstream immutable targets and codec key generation.
- `TemporalStartIntent` binds an execution to that snapshot and request digest
  with an operation, effect and current authority reference.
- `ExactTemporalStarter` authorizes and verifies before dispatch, records a
  durable start fence before network I/O, rejects duplicate reuse, records the
  returned native Run ID after exact read-back and refuses to replay an unknown
  start. A pinned snapshot supplies the native pinned-version override for its
  exact deployment name and build ID; it does not rely on current/ramping queue
  routing to select that build. Auto-upgrade requires replay evidence and an
  explicit auto-upgrade override.
- `TemporalExactRunBinding` makes Run ID mandatory. `exact_workflow_handle`
  always passes that Run ID; it has no “latest run” fallback.
- `DynamoTemporalStartStore` uses an adopter-supplied encrypted pk/sk table,
  scoped exact-key reads and conditional transactions. The host owns table
  provisioning, permissions, backup and retained lifecycle. Its permanent
  execution fence is never TTL-expired to enable a duplicate start.
- `pinned_data_converter` resolves the approved codec Secret ARN and exact
  Version ID. Starter, worker and recovery reader must use the same retained key
  generation; replacing an active key must not make old histories unreadable.

The adopter still owns its workflow's input schema and business semantics. The
SDK does not inject new keys into an existing input or Update handler. A new
workflow input contract requires an explicit version and compatibility lane.
An in-workflow binding handshake, if required by the adopter, reads the actual
native execution and verifies the same snapshot rather than trusting a client
argument.

Resume/expiry delivery must persist its delivery intent before dispatch, retain
the stable native Update ID, and address the registered exact run. Unknown
acceptance is inspected or retried only under the same approved idempotency
contract and exact run. `ACCEPTED` does not mean that the Update completed or
that the application reached its terminal business state.

### Worker, queue and retention evidence

Worker Versioning requires an approved compatible server/SDK/UI capability
observation. Current Temporal documentation lists self-hosted minimum Server
1.29.1, UI 2.38.0, CLI 1.4.1 and Python SDK 1.11. The Console adapter is checked
against Python SDK 1.33.0; compatibility must still be verified against the
actual provider before enabling routing.

`PINNED` fixes a workflow to a Worker Deployment Version. It does not pin a
remote model, tool, Lambda alias, runtime endpoint or secret. The execution
snapshot must retain immutable downstream bindings independently. `AUTO_UPGRADE`
requires actual replay evidence and deterministic versioning/patching. Legacy
experimental pre-2025 versioning must not be silently treated as the current
Worker Deployment API.

Queue observations separate Workflow and Activity task types. Enhanced native
Describe statistics are approximate and publish that limitation. Missing
statistics stay unavailable. Shared queue aggregates and pollers are withheld
unless independent allocation proves an application-exclusive queue or
isolated namespace. A caller-supplied label does not isolate a native aggregate.

Native poller identities are hashed opaque references and initially unjoined.
They cannot certify a release, task identity, image or usable worker. A verified
join needs current independent compute/image/configuration identity, actual
native polling and an unexpired ready/draining observation. “Service exists,”
“task is running,” “ready endpoint returned true” and “backlog is zero” each
establish different facts.

Routing is a reviewed plan effect with the native conflict token, current
authority, verified candidate compute/pollers and independent route read-back.
The adapter forbids ignoring missing queues and forbids routing with no pollers.
A lost routing response persists uncertainty; it does not trigger blind
compensation over a newer target epoch.

The optional routing planner returns the closed common `PlanProjection`
contract, with its exact authorized scope, immutable plan digest and current
status revision. Its explicit `runtime_routing` purpose and tagged
`runtime-routing-input` subject connect the reviewed input artifact and runtime
binding to the independently verified Temporal target. A callback returning an
arbitrary provider object cannot become an approved plan. Without this installed
planner the planning route returns unavailable; it never performs routing.

Old workers, signed assets, contracts, downstream versions and codec generations
remain available until required runs/updates drain and history/recovery retention
permits removal. A changing desired version is not evidence that an old worker
can be deleted.

## Identity and attestation

An IdP claim or mTLS certificate authenticates a subject under its configured
trust relationship. Its authorized action, environment, tenant and run authority
are separate current checks. Build, publisher, deployment executor, probe,
workload and human-review identities must not be collapsed into one role.

SPIFFE/SPIRE may be supplied by an approved identity adapter; AIGP does not
implement a replacement attestor or treat a manifest SPIFFE ID as an SVID.
SPIRE registration associates identities with selectors, independently attests
the node and locally attests the workload process before issuing an SVID.
Attestation evidence and current scope-policy decisions remain necessary even
when the workload has a certificate.

Workload identity observations must identify their attestor, trust domain,
subject, binding, acquisition/expiry and verification evidence. Self-reported
environment variables, tags and Temporal poller strings are not independent
workload identity evidence. JWT-SVID consumers also need audience and replay
controls; use X.509-SVIDs where their transport supports them.

## Validation boundaries

Controlled tests prove API and adapter behavior under injected provider
responses. They do not prove that an external adopter, shared service or native
worker has been deployed. Native validation requires actual credential/namespace
denial controls, current provider versions, immutable image/configuration
read-back, exact native runs, both task types polling, actual replay histories,
lost-response recovery, retained-key reads, required telemetry and owned cleanup.

Every observation carries source, acquisition/expiry, availability and scope.
Stored observations expire; future-invalid acquisition times cannot certify
health. Metric windows, coverage and unavailable quantities are explicit.
Raw history payloads, failures, headers, review rationale, business documents and
unapproved metadata never enter the generic operational API.

Primary-source guidance checked on 2026-10-21:

- [Temporal Worker Versioning](https://docs.temporal.io/production-deployment/worker-deployments/worker-versioning)
- [Python workflow versioning](https://docs.temporal.io/develop/python/workflows/versioning)
- [Python replay testing](https://docs.temporal.io/develop/python/testing-suite)
- [SPIFFE concepts and SVIDs](https://spiffe.io/docs/latest/spiffe-about/spiffe-concepts/)
- [SPIRE registration and attestation](https://spiffe.io/docs/latest/spire-about/spire-concepts/)
