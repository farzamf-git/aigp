# Integrating an application with AIGP onboarding

> **Target design (plan BLD-1, EXE-1):** "application onboarding" is replaced by
> use-case onboarding: the Builder onboards a build (CI in Build, with the
> generated hook-up kit) and the Executor runs the deploy lifecycle (CD in
> Execution, through the per-stage Step Functions hook-up flow). This page
> describes today's interface. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

This interface is application independent. AIGP does not import the application’s business code or guess its settings, schemas, deployment targets, credentials, or workflow. An installed AIGP SDK is a library used by the application or its CI process; it is not a separately deployed global SDK service. The hosted Console and authenticated SDK client use the same API.

## Responsibility and trust

The platform administrator configures approved organisation allocation policies, shared service and identity bindings, source verification, compiler adapters, effect adapters, and execution authority. An application supplies its manifests, public schemas, settings validation, source/CI attestations, runtime and deployment adapters, independent read-back, and observations. The platform can expose an interface before a native adapter is connected; absent native authority or evidence is an explicit unavailable result.

Display names, `owner_ref`, use-case labels, repository metadata, catalog entries and resource tags do not issue permissions. Allocation is authorised in the organisation and creates a quarantined application/environment binding. The current authority owner must explicitly grant the server-allocated composite application/environment scope to builder, operator, observer and workload identities. Onboarding, contracts and configuration use that composite scope; Temporal actions additionally require their exact canonical environment grant. A browser cannot write an actor, grant, provider factory, observed status, generation, scope, credential, verification record or retirement-readiness record.

An organisation grant exposes only allocation policies and registration directory records in the caller's current trusted security domain, including for wildcard action grants. Directory cursors also bind that domain. Cross-domain enterprise directory access needs a separate future approved policy; it cannot be inferred from an organisation grant.

## Calling sequence

All mutation bodies use the following envelope. Create commands require revision zero and no subject. Updates and decisions use the exact revision and subject returned by the preceding read. Unknown nested fields, Boolean/string revisions, non-finite JSON, duplicate keys and oversize/deep input are rejected.

```json
{
  "schema_version": "aigp.onboarding.v1",
  "expected_revision": 0,
  "subject_ref": null,
  "payload": {}
}
```

Send a new `Idempotency-Key` for each distinct command. Reusing a key for different validated content produces a conflict. Reusing it for identical content returns the original accepted response, including its original revision and state. Use a GET to refresh current state; an accepted operation response is not proof that the operation completed.

1. Read `GET /v1/onboarding/allocation-policies`. Its `{items, next_cursor}` response contains only policy choices authorised for the signed-in principal. Request `POST /v1/onboarding/applications` with organisation, display name, use-case, owner, security domain, classification, source repository and canonical `environment_refs`. The server chooses application/binding/scope references.
2. After the authority owner grants exact application/environment access, read the application environment and schema inventory. The common prefix is `/v1/onboarding/applications/{application_ref}/environments/{environment}`. URL-encode reference path segments. Environment references must retain their `environment:` prefix; display slugs are not aliases.
3. Export source-bound manifests and non-secret schema/configuration inputs from the application’s approved CI. The platform’s trusted resolver verifies attestations before consuming their bytes. Artifact inventory uses the exact digest, size, schema, publisher, source and signature references; it does not fetch arbitrary browser-supplied URLs.
4. Create `POST {prefix}/drafts` with source revision, SDK release, selected capability IDs, system manifest, owner configuration draft references, requested service references and partner mode. Editing a draft invalidates its prior validation. Saving configuration is not deployment.
5. Save contract and configuration drafts through `{prefix}/contract-drafts` and `{prefix}/configuration-drafts`; use the returned owner schema fields. Run their validate/compile routes. Public interfaces, application settings and inherited control fields have different owners. A settings schema does not establish custom validator or business semantics.
6. `POST {prefix}/drafts/{draft_ref}/validate` requires the draft revision and produces an immutable effective binding snapshot only after trusted source/configuration validation and actual verified bindings. Planned future outputs require a bootstrap plan first; unresolved planned slots cannot enter the final snapshot.
7. Create `POST {prefix}/plans` with purpose, its discriminated typed subject and explicit removal/replacement flags. Supported purposes are bootstrap, contract publication, registration, activation, compensation, retirement and runtime routing. Missing planner/effect/owner/authority ports remain closed. The response is `{plan, status, status_revision, eligibility}`. Plans are immutable; decision and operation status are separate mutable records.

Runtime routing uses purpose `runtime_routing` with subject `{kind: "runtime-routing-input", input_artifact, runtime_binding_ref}`. The input artifact must exactly match the authorized scoped inventory and verified bytes. A registered planner must include the exact runtime binding revision in its read set and register purpose-specific effects with current authority. Routing neither registers an application nor activates its admission state.
8. Review the effects, exact source/artifact digests, owner receipts, dependency DAG, target epochs, read set, required checks, retention/compensation policy and expiry. `POST {prefix}/plans/{plan_ref}/approval` requires the status revision, exact plan digest, decision and reason. Domain actions are checked in addition to platform approval authority.
9. `POST {prefix}/plans/{plan_ref}/apply` requires the current status revision, approved plan digest and approval reference. It returns HTTP 202 with a durable queued operation. If queue delivery fails, acceptance and its outbox remain persisted.
10. Read `GET {prefix}/operations/{operation_ref}` and its `/events`. The projection distinguishes undispatched, dispatching, provider waiting, uncertain, applied and independently verified effects. Native operation handles are private server records, not browser controls.
11. A lost response does not authorise replay. `POST {prefix}/operations/{operation_ref}/reconcile` with the current operation revision requests read-back or polling of the exact original provider handle. Read recovery uses current independent service read authority even if the original mutation grant expired. It does not revive that grant. An additional mutation needs the approved continuation port and current authority.
12. Activation changes admission only after actual boundary effects and required independent proof. Dashboard `ordinary_traffic_verified` becomes true only for the current desired generation with passed, unexpired observations. Missing, stale or unsupported observations remain Unknown. Registration, configured state and provider completion do not imply application health.

The JSON schemas and paths in the installed API’s OpenAPI document are authoritative. Page responses use `{items, next_cursor}`. Cursors are signed and bound to scope, record kind, filter/page size and expiry; neither cursors nor opaque references are authorization.

## Approved platform adapter ports

The Console loads its adapter composition only from deployment configuration `AIGP_CONSOLE_ONBOARDING_FACTORY=module:function`. Requests cannot choose an import. The trusted factory receives the lifecycle service and configures the following ports without replacing its persistence or command safety:

| Port | Required behaviour |
| --- | --- |
| `validator(draft, binding, principal, payload)` | Verify source/CI policy and exact schemas/settings; return `EffectiveBindingSnapshot` with exact draft revision, verified resolved bindings, artifacts and complete read set. No ambient application settings import. |
| Purpose-keyed planner receiving the payload, binding and principal | Return `PlanPreview` with exact typed effect payload artifacts, dependency IDs, preconditions, required independent checks and compensation/retention policy. The server adds the exact environment-binding revision fence. |
| `adapters[kind]: RegisteredEffect` | Register fixed owner, adapter version, owner payload model, allowed actions and purposes. Resolve actual canonical provider/resource/owned-entry identity. Validate an independently obtained ownership receipt. Declare destructive/replacement effects explicitly. |
| `EffectAdapter.start(context)` | Perform only the reviewed owned effect; return Completed, Started with the actual provider handle, or Uncertain. Exceptions after potential dispatch are uncertainty, not permission to retry. |
| `poll(context, external)` | Observe the exact persisted original native operation handle. Do not allocate or substitute another handle. |
| `reconcile(context)` | Independently resolve an uncertain owned effect without issuing the mutation again. |
| `read_back(context)` | Acquire exact scope/target/digest/version/freshness proof and evidence artifact bytes. Provider “accepted” or “succeeded” is insufficient by itself. |
| `authority.approve / issue / authorize` | Authorise plan effects from current grants. Recheck per native mutation; tokens do not create permanent authority. Recovery read identity is independent and cannot extend the original mutation permission. |
| `read_set_resolver(binding, subject)` | Independently read a source, parent, binding or provider precondition, including its logical revision/digest/native version and expiry. Unsupported native preconditions need explicit policy and reconciliation. |
| Contract/configuration service hooks | Supply approved source/schema inventory and pure settings validation. Contract publication uses the common plan/effect engine, never a direct publish bypass. |
| Native observation ports | Register exact scoped inventory and independently acquire runtime health, end-to-end traces, costs, identity and provider/workflow status. Keep freshness and coverage explicit. |

The service’s `replace_binding_intent` is a trusted owner port, not an HTTP write route. It only accepts registered desired binding fields, preserves immutable application/scope identity, performs exact revision CAS and increments desired generation only when intent changes. Observation writes do not increment desired generation.

## Persistence and recovery

Production uses consistent scoped DynamoDB reads and conditional multi-record transactions. It does not scan the table. Operation acceptance, plan status, grant reference, event and initial outbox commit atomically. Provider dispatch intent and the exact target fence persist before a native call. Target epochs, unresolved fences, current authority and independent read-back prevent conflicting operations or duplicate writes after a lost response.

Artifact bytes live in the deployment-approved S3 bucket under scope/ref-derived keys, with create-only writes and exact digest/size verification. Inventory records bind `required_read_actions`; download requires those actions and `onboarding:read` in the exact composite scope. Compiled settings and wiring require `configuration:read`; approved source/model artifacts require `contracts:read`. Other artifacts default to the separate `onboarding:artifact:read` action. Knowing an artifact reference does not grant access. Large command responses are immutable artifact references. Durable command replies preserve the original response; current GET projections remain separate. HMAC cursor keys come from the retained secret’s `cursor_key`, never a browser request.

The `dispatch_pending(scope)` port retries undelivered initial and reconciliation outboxes in an approved exact application scope. Configure a trusted scoped sweeper/continuation runner for unattended recovery; this port is not a public “run everything” API. Scheduled mutation continuation must use `continue_approved(scope, operation_ref, expected_revision)` and recheck the original approved current grant. Read reconciliation never starts remaining undispatched effects.

Do not remove an unresolved target fence because a lease expired. Reconcile the actual provider state and ownership first. Do not treat a storage timeout as proof of a stale revision or failed command; retry the identical idempotency key and inspect the durable record.

## Retirement and retained dependencies

Retirement is a reviewed finalization transaction. An independent owner verifier writes `RetirementReadiness` and five current `VerificationRecord` checks: `workflow-drain`, `human-work-drain`, `financial-reconciliation`, `retention-policy` and `owned-inventory`. Every check is scoped to the exact environment binding and owned-inventory digest, has passed, and carries unexpired evidence bytes. The readiness record binds the exact binding revision and desired generation.

The platform independently queries the entire application’s scoped operation inventory; an applicant cannot hide outstanding work by omitting it from a manifest. Unresolved operations and uncertain dispatched effects block retirement. Historical contract/configuration/runtime dependencies, audit evidence and financial records follow retention policy. Shared service infrastructure is not owned by an application allocation: only the independently verified application entry may be removed. Destruction or replacement requires the explicit flag in the immutable reviewed plan and an adapter whose ownership rules permit that action.

If drain, identity, cost reconciliation, provider ownership or retained-history evidence is unavailable, retirement stays blocked. There is no automatic rollback of irreversible work; compensation is a separately planned, currently authorised operation against verified owned postimages.

## Evidence classes

The lifecycle tests use controlled adapters for concurrency, revocation, stale generations, lost responses, native-handle persistence and recovery. They do not certify a cloud/runtime provider or an application. Live deployment acceptance must separately verify AWS persistence, identity boundaries, exact hosted assets and configured adapter outcomes. An AIGP release can be available while an application’s source/provider ports remain unconfigured.
