# Approved native application adapters

AIGP hosts application-owned validators and deployment effects through one fixed
interface. Applications supply their own settings and implementation; AIGP does
not import business-domain rules into the platform or infer readiness from a
successful infrastructure deployment.

## Deployment authority

The existing immutable, versioned `AIGP_CONSOLE_ONBOARDING_CONFIGURATION` S3
reference selects `AwsPlatformConfiguration`. Two optional fields extend it:

- `application_adapters`: one adapter per exact allocated application,
  environment and authority scope.
- `consumer_projection_bindings`: exact approved native observation partitions.

Empty defaults preserve existing registration receipt bytes. Nonempty adapters,
feeds, permissions, sources, compiler baselines and actor configuration
participate in registration authority. A native plan also contains a host-owned
read-set digest of its entire approved adapter. Changing any installed package,
source signer, settings, permission or parent requires a fresh plan.

Each application adapter contains these reviewed fields:

| Field | Authority |
| --- | --- |
| `adapter_ref`, `application_ref`, `environment`, `scope_ref` | Exact allocated profile; cross-scope aliases are rejected. |
| `target_binding_ref`, `account_id`, `region` | Deployment target selected by the platform. |
| `installation` | Installed distribution, version, complete installed-tree digest, source-owned `module:factory`, and reviewed wheel artifact digest. |
| `source` | Exact schema and DSSE artifact descriptors; expected repository/revision, builder/signer pairs, export parameters, source subject and inventory reference. |
| `allowed_actions`, `allowed_owners`, `allowed_purposes`, `allowed_target_identities` | Finite reviewed capabilities; the consumer cannot extend its execution authority. |
| `configuration`, `configuration_digest` | Private application adapter settings and their exact digest. This object is not returned as an authoring projection. |
| `parent_profiles`, `rule_sets`, `parent_read_set_refs` | Platform-owned inheritance and compiler authority. |
| `native_permissions` | Closed native actions and exact native resources for hosting IAM synthesis. |

The loader hashes installed distribution-owned file bytes before import. It
rejects files outside the installed root, symlinks, unowned import origins,
namespace packages, conflicting already-imported modules, reserved platform or
standard-library owners, and a changed version or tree. Source-signature
verification uses the original DSSE pre-authentication bytes and an enabled
asymmetric KMS `SIGN_VERIFY` key with the reviewed algorithm. Neither a browser
payload nor a signed manifest chooses an import, path, credential or endpoint.

The complete generated JSON schema is `AwsPlatformConfiguration.model_json_schema()`.
Source artifacts are scoped immutable repository artifacts, not external URLs.
The fixed installed factory must be present in the reviewed API/worker bundle.
Do not install a package at request time.

## Fixed factory interface

The reviewed entry point is called as `create_adapter(approved_configuration)`.
It returns a plain mapping with only the following keys:

| Hook | Return |
| --- | --- |
| `settings_validator(settings)` | Complete validated application settings as JSON. Required. |
| `configuration_values(context)` | Exactly `application_settings`, `runtime_bindings`, and `ci_requirements`. Optional; it cannot replace source, target, owner mappings, parents or rules. |
| `authoring_choices(context)` | Only `required_inputs`, for safe display. Optional. |
| `planners` | Purpose-to-callable mapping. Each callable receives context and returns `PlanPreview` JSON. |
| `effects` | Kind-to-descriptor mapping described below. |

Compiler inputs come from the verified source inventory and reviewed platform
parents. Signed owner mappings must agree with the draft's owner schemas,
parent schemas and owner rules. The full application validator runs after
inherited SDK owner configuration is assembled. A context-local validator
selection keeps simultaneous application compilation separate. The native draft
validator reads the exact generated bundle manifest and current compilation
record, recomputes the compiler output with current parents/source/settings,
verifies every generated file, and creates the effective binding snapshot with
real artifact, configuration, contract and reference digests. Snapshot read-sets
include the current configuration draft, compilation, parent profiles, adapter
and environment binding. Activation inherits those fences. A changed draft or
foreign bundle cannot produce an activation plan. `ready_for_certification`
remains a compilation state; it does not establish that CI or evaluation gates
have passed. A missing
adapter, unimported source, unavailable source verifier or unsupported selected
boundary fails closed.

A descriptor has exactly these fields:

```text
owner, adapter_ref, adapter_version, actions, purposes, destructive,
replacement, payload_schema, start, poll, reconcile, read_back,
ownership_validator, target_identity_resolver
```

The payload uses a bounded local JSON schema. Remote schema references and
arbitrary Python payload types are rejected. Several application scopes can
share an identical kind/descriptor; dispatch chooses the exact current scope's
installed hooks. Conflicting descriptors fail at startup.

Effect hooks receive a detached context containing `binding`, private
`approved_config`, actual validated `payload`, and `plan`, `operation`, `effect`,
`grant`. Ownership and target hooks receive the effect projection. Planner
context has the full plan request as `payload`. Two trusted scoped callbacks
are available:

- `put_artifact(document, schema_ref)` writes an immutable content-addressed
  artifact and its scoped read inventory, returning `ArtifactRef` JSON.
- `current_target_epoch(target_identity)` returns the fence epoch only for an
  exact deployment-approved target identity.

Hooks cannot use a caller-supplied import or broaden these callbacks. Native
effects must include their own action in `required_grant_actions`; approving a
plan is not a mutation grant. Cognito groups and scoped actions are reread
before each mutation, along with current source signer authority. Recovery
uses the current platform composition's independently scoped read authority;
it does not renew the original human grant.

Lifecycle statuses are closed mappings:

```json
{"state":"completed","reason_code":"verified"}
{"state":"uncertain","reason_code":"provider-proof-pending"}
{"state":"started","external_operation_ref":"operation:opaque","provider_profile_ref":"profile:approved","poll_policy_ref":"poll:bounded"}
```

A lost response must return uncertain. The executor journals intent before the
provider call and will reconcile the original handle without replaying a paid
request. The consumer must also journal any ordinary request before dispatch.

`read_back(context)` returns one to 32 proof objects with exactly:

```text
subject_ref, subject_digest, check_id, check_version, source, outcome,
observed_at, expires_at, coverage, evidence
```

Proofs must match the reviewed effect target and desired postcondition, be
observed after actual dispatch, have a current lifetime no longer than 300
seconds, and satisfy required check identifiers/versions. AIGP stores the
content-safe evidence artifact and a verification record. Failed, unavailable,
missing, stale or mismatched application evidence cannot activate admission.
Infrastructure readiness, catalogue registration, controlled test evidence and
ordinary provider traffic are separate claims.

## Native permissions

`NativePermission` accepts a fixed action allowlist and exact resource ARNs in
the adapter's approved account and Region. It excludes Scan, Delete, Sign,
arbitrary policy JSON and wildcard actions/resources. Source verification adds
`kms:DescribeKey` and `kms:Verify` only for the exact approved signing key ARNs.

DynamoDB permissions explicitly select one isolation mode:

- `exact-partitions`: one of literal `leading_keys` or reviewed literal
  `leading_key_prefixes`. Hosting IAM may append a single suffix wildcard to a
  reviewed prefix; the configuration cannot contain wildcard characters.
- `dedicated-table`: exact table ARN plus `ownership_receipt_ref`. The deployment
  must independently verify that this table is dedicated to the approved
  application before granting access. A reference alone is not native proof.

Legacy journals keyed only by request IDs or hashes need application-dedicated
tables until their owner introduces application-prefixed keys. Do not grant
unfenced access to a shared journal. A consumer must pin secret versions and
verify returned version metadata; only secret references belong in deployment
configuration, source manifests and generated artifacts.

## Authoritative operating feeds

A `ConsumerProjectionBinding` selects an exact table ARN/Region, partition key,
partition value, sort key, allowed resources, allowed sources, allowed trace
operations, cost kinds, freshness bound and finite query limits. The native
reader uses only strongly consistent DynamoDB `Query` on the exact partition;
it never scans. All returned rows and pagination keys must remain in that scope.
A conflicting duplicate event, foreign row, unapproved source, non-finite amount,
invalid time or changed continuation invalidates the whole read. A bounded read
reports truncation; missing data does not become zero.

Every row is a closed `aigp.consumer-observation.v1` record with:

```text
schema_version, event_ref, event_type, application_ref, environment, scope_ref,
resource_ref, owner_ref, source, evidence_class, billing_class, observed_at,
expires_at, release_ref (optional), payload
```

Its native sort key equals `event_ref`. Use stable, chronologically sortable
event identities when a partition needs a most-recent-first bounded read.
Event identities and ledger event references must remain stable across retries.

| Type | Payload |
| --- | --- |
| `cost` | kind, finite amount, currency, completed window, ledger/event refs, optional price version and attribution rule. The event ref equals the ledger event ref. |
| `budget` | budget ref, scope, period, currency, finite limit/reserved/usage, explicit supported and configured actions. The provider selects the newest snapshot per budget. |
| `metric` | requests/errors/tokens as `Sum`/`Count`; duration as `p95`/`Milliseconds`; finite value and completed window. |
| `health` | healthy/degraded/unhealthy and a bounded reason code. |
| `trace` | trace/span/parent refs, approved operation code, start/end and ok/error. |

Evidence class (`provider-live`, `local-deterministic`, `source-reviewed`) and
billing class (`application-usage`, `validation-canary`, `platform-overhead`)
are independent. A validation canary is not application usage. Priced usage is
not a metered invoice: the default feed cost kinds exclude `billed`. A separate
reviewed invoice source must explicitly enable that kind. Shared infrastructure
requires an attribution rule.

Feeds carry no customer documents, request/response bodies, credentials,
bearer tokens or free-text consumer log messages. Telemetry summaries are
created from closed status enums. The native providers are:

```text
aigp_console_api.providers.aws.consumer_finops:factory
aigp_console_api.providers.aws.consumer_telemetry:factory
aigp_console_api.providers.aws.consumer_observations:factory
```

The first two fit the existing FinOps/telemetry ports. Native platform composition
also attaches `consumer_observation_provider`, exposing measured application
metrics and health with canonical application identity, authority scope,
freshness, coverage, source, release and traffic classes. Infrastructure
readiness never supplies business health. Older health remains explicitly stale.

## Validation

`test_approved_application_onboarding.py` exercises the real host source-import,
authoring, compiler, planner, approval, grant and executor path using two isolated
applications and real local ECDSA signatures with a KMS-shaped controlled client.
It checks source tampering/revocation, installed-origin conflicts, current group
revocation, independent ordinary read-back, uncertainty recovery without replay,
receipt compatibility and native permission fences.

`test_approved_consumer_projection.py` checks exact native queries, scoped aliases,
closed bodies, Decimal handling, source/freshness/accounting classes, budgets,
metrics, health, deduplication and bounded pagination. Native Lambda metric
pagination tests independently ensure partial windows stay partial. These are
controlled provider-port tests and do not constitute live AWS certification.

Primary protocol references: [DSSE protocol](https://github.com/secure-systems-lab/dsse/blob/master/protocol.md),
[SLSA provenance](https://slsa.dev/spec/v1.0/provenance),
[KMS Verify](https://docs.aws.amazon.com/kms/latest/APIReference/API_Verify.html),
[DynamoDB Query](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_Query.html),
[DynamoDB fine-grained access](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/specifying-conditions.html),
[CloudWatch GetMetricData](https://docs.aws.amazon.com/AmazonCloudWatch/latest/APIReference/API_GetMetricData.html).
