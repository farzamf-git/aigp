# AIGP Console API

The Console API is the product-neutral composition boundary for AIGP's Control,
Build, and Execute planes. It exposes stable UI contracts while delegating
domain behavior to the Runtime and Delivery SDKs.

Run locally:

```bash
uv run aigp-console-api
```

Development authentication is explicit and header-based. Production deployments
must configure an Identity capability token verifier and disable development auth.
For Cognito, authorize APIs with the short-lived access token. Application
tenant, scope, and authentication-context claims that are not native access
token claims must be projected by a Pre Token Generation V2 trigger; storing
custom attributes on a user does not by itself add them to the access token.
The Console rejects missing or unmapped identity claims with a bounded `401`
rather than leaking provider details.

Hosted execution requires the `aws` extra and uses adaptive, bounded SDK
retries:

```bash
uv sync --package aigp-console-api --extra aws
```

The API accepts CI/CD commands, writes an idempotent projection, and dispatches
bounded events. Adopter workers own the actual CodeBuild/CodePipeline execution
and return evidence through projection adapters.

> **Target design (plan CTL-3, BLD-2, EXE-1):** CI runs in Build and CD in
> Execution, from a CI and CD baseline that Control defines at the hub; spokes
> add or tighten steps, never remove one. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

Approved consumer observation storage has a separate retention clock from
current-proof freshness. The pinned platform configuration's
`consumer_observation_retention_seconds` defaults to thirty days, bounded from
one to ninety days. Cost/request/trace history retains original timestamps and
provenance; expired observations remain stale and cannot establish current
health, budget availability or activation. Both receiver writers and exact
partition readers use that reviewed value. Bounded queries report partial
coverage, and legacy short-TTL data already deleted cannot be recovered.

The committed [`openapi.json`](openapi.json) is generated with:

```bash
uv run aigp-console-openapi
```

Known native success and settled accounting do not establish acceptance when
the original captured delivery is unverifiable. The distinct
`aigp.acceptance-terminal-nonacceptance.v1` proof preserves the original
plan, effective snapshot, source revision, SDK release, reader/configuration
digests and claimed target epoch. It is never a provider-failure proof or a
successful postcondition.

An installed owner can publish a separately signed, operation-bound
`resolve-nonacceptance` permission through
`POST .../coordination/nonacceptance-permissions`, using the current scoped
`onboarding:fence:authorize` action. The closed payload selects only the
approved policy and signed artifact. The native port authenticates the
original dispatch receipt and historical owner statement, reads every current
approved native pin, preserves immutable old liabilities and validates the
operation's exact SDK reservation/settlement deltas against captured counters.
Actual admitted UTC window keys govern those deltas; an untouched historical
window must remain byte-identical. This check covers the originally signed
counter keys. A separately trusted retained source reader supplies the complete
native settlement evidence, including any newly admitted windows, without
claiming successful business verification or delivered usage outboxes.

Normal read-only reconciliation can consume this current permission after the
original acceptance grants expire or are revoked. Its final transaction checks
the exact permission, grant-use index, original receipt, current owner
publication, preserved legacy records and infrastructure together with the
current operation, effect, source snapshot and target claim. It invalidates the
acceptance plan, records `terminal_disposition=acceptance_not_established`,
and releases only that claim at its existing epoch. It does not change
admission, grant authority, money, delivery obligations or another unresolved
claim. A separate revoke command can revoke the new resolution permission.

The hosted bridge reads the normal published original observation with its
original timestamps; it neither invokes another effect factory nor renews
proof freshness. An SDK upgrade must retain an explicitly compatible recovery
deployment until original attempts are resolved. Skipping an incompatible
factory, reinterpreting an old plan with a new SDK, or signing new timestamps
around expired read facts does not provide recovery authority.

An approved platform profile change uses the ordinary registration-input and
bootstrap plan/approval/apply flow to refresh an existing catalogue entry.
The new `platform-catalogue-refresh` effect pins the complete prior entry and
service projection, including both revisions. Application, environment,
service, owner, provider binding, provider and location identities must stay
unchanged. A conditional transaction updates both records and creates an
immutable history record; changed state or authority requires a new review.
Preparing inputs or importing source does not update registered services.

`GET /v1/onboarding/applications/{application_ref}/environments/{environment}/registered-service-history`
returns scoped, paginated prior/current catalogue transitions and requires
`registry:read`. Original operations, proofs and registration records remain
in the history. A worker continuation may recognize only the exact transition
written by its own current operation; another operation or subsequent record
change invalidates its read set. Refresh evidence covers catalogue metadata
only. The resulting service projection is configured or unavailable, with
no carried-forward runtime observation, health, budget, invoice or traffic
acceptance claim. Environment bindings and admission state are not changed.
The historical `platform-catalogue-registration` payload and adapter remain
unchanged for existing create plans.

An existing allocated or active application can add an environment through
`POST /v1/onboarding/applications/{application_ref}/environments`. Use the
current application registration's `ref` and `revision` as the mutation
envelope's `subject_ref` and `expected_revision`; its payload contains
`organisation_ref`, the new `environment_refs`, and exactly one explicit
`allocation_policy_ref` per new environment in `allocation_policy_refs`.
The caller needs `onboarding:allocate` for the organisation, canonical
application, each new environment, and each policy's exact composite scope.
Policies must agree with the persisted application's domain, owner,
repository and data classification.

The transaction appends environments to the registration with a revision
check and creates their binding, admission and scope index. Existing
environment records remain unchanged. New admissions are quarantined;
allocation does not execute a provider adapter, establish usage evidence,
or enable business traffic. Reusing an accepted idempotency key returns its
original reply; changed content, stale revisions, reused scopes and retiring
applications fail closed.

Ordinary onboarding coordination uses a maximum twenty-minute window for
new owner review evidence, current owner observations, console-issued plans,
owner coordination permissions and approved native application execution
permissions. Issuers still take the earliest applicable plan, signed owner
statement and authenticated identity expiry. Current native reads, exact
read-set comparisons, scoped permissions and transaction revision checks
continue to run at their existing boundaries.

New owner publication requires `aigp.coordination-owner-statement.v2`, whose
signed interval is at most twenty minutes. The v1 reader retains its historical
thirty-minute limit for authenticating previously issued original bytes; a
new v1 publication is rejected. Replaying an already accepted command returns
its original stored result. None of these limits renews an existing record:
stored observations, reviews, plans, grants and signed statements keep their
actual timestamps and remain unusable once expired.

The safe identity-directory response retains its sixty-second limit.
Actual Cognito token expiry, maintenance permissions and evidence,
financial retention and reservation windows, and provider timeouts are
independent of the ordinary workflow maximum.
