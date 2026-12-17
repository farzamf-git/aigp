# Approved platform service registration

The built-in composition registers application-owned entries in AIGP's shared
service catalogue. It uses the same immutable plan, independent approval,
current-authority execution, durable effects, target fences and independent
read-back as other onboarding providers. It is use-case independent.

**Catalogue registration does not deploy a workload or admit traffic.** A
registered gateway reference does not configure a route; an identity reference
does not create credentials or grants; a budget reference does not enforce
spending. Entries with approved service handles are configured bindings; absent
handles are explicitly unavailable. Admission stays quarantined. Application
source, settings validators, deployment adapters, actual boundary enforcement,
native telemetry and end-to-end acceptance remain separate provider ports.
There is no application import, manifest-selected factory or activation bypass.

The pure preparation command validates the private AWS composition schema and
writes a new private evidence directory without contacting AWS:

```sh
uv run --frozen python apps/console/infra/tools/platform_config.py \
  --source /absolute/private/platform-configuration.json \
  --output /absolute/private/prepared-platform-configuration \
  --bucket <independently-verified-manifest-bucket>
```

It does not upload an object or manufacture a native VersionId. The native
create-only upload receipt supplies the exact version before guarded deployment.

For an existing allocation, supply an independently selected snapshot before
preparing a replacement configuration:

```sh
uv run --frozen python apps/console/infra/tools/platform_config.py \
  --source /absolute/private/platform-configuration.json \
  --allocated-bindings /absolute/private/allocated-bindings.json \
  --output /absolute/private/prepared-platform-configuration \
  --bucket <independently-verified-manifest-bucket>
```

The snapshot has exactly `schema_version` and `bindings`:

```json
{
  "schema_version": "aigp.platform-registration.allocated-bindings.v1",
  "bindings": ["<complete actual EnvironmentBinding record objects>"]
}
```

The string above is an illustrative placeholder; each array item must be a
complete, schema-valid `EnvironmentBinding` object from the selected allocation.
The closed snapshot accepts 1–128 records and at most 512 KiB. Binding refs,
scopes and application/environment pairs must be unique; each ref must match
its canonical allocated scope. Unexpected fields, duplicate JSON keys and
malformed records fail before a candidate directory is created.

For each supplied record, preparation uses the same `profile_for` comparison
as the runtime provider. Application, environment and scope must select an
exact approved profile. Security domain, allocation policy, source policy and
platform baseline ref/version/digest must match that profile. A new platform
baseline cannot silently reinterpret an existing allocation. An explicit
owner-authorized migration is a separate operation; this command changes
neither the profile nor the binding.

The preparation receipt binds the snapshot's exact bytes and labels the result
`offline-supplied-binding-snapshot`. This proves compatibility only for the
supplied snapshots. It proves neither their freshness nor complete allocation
coverage, current native state, migration authority or live compatibility.
Fresh independent checks remain required before deployment. Callers that omit
`--allocated-bindings` retain their existing candidate bytes, digest and receipt
shape, and prove only the existing pure schema/canonical-byte preparation.

## Deployment configuration

The administrator produces a `PlatformConfiguration` document from
`aigp_console_api.onboarding.platform`:

```json
{
  "schema_version": "aigp.platform-registration.v1",
  "profiles": [
    {
      "allocation_policy": {
        "policy_ref": "policy:approved-app-test",
        "organisation_ref": "organisation:enterprise",
        "environment": "environment:test",
        "security_domain_ref": "security-domain:enterprise",
        "permitted_owner_refs": ["owner:approved-team"],
        "permitted_repository_refs": ["repository:approved-platform-metadata"],
        "permitted_data_classification_refs": ["classification:synthetic"],
        "platform_baseline_ref": "control:approved-enterprise",
        "platform_baseline_version": 1,
        "platform_baseline_digest": "sha256:<actual-reviewed-baseline-digest>",
        "source_policy_ref": "source-policy:platform-registration-metadata",
        "application_ref": "application:approved-app",
        "scope_ref": "application-environment:approved-app-test"
      },
      "source_revision": "<actual-reviewed-metadata-source-revision>",
      "sdk_release_ref": "sdk:aigp-python@0.3.0",
      "services": [
        {
          "service_ref": "service:approved-registry",
          "owner": "registry",
          "display_name": "Enterprise registry",
          "provider_binding_ref": "<actual-approved-provider-binding>",
          "configuration_digest": "sha256:<actual-reviewed-configuration-digest>",
          "policy_ref": "policy:approved-registry",
          "provider": "aws",
          "location_ref": "region:us-west-2"
        }
      ]
    }
  ],
  "actor_usernames": {
    "<normalized-approved-human-subject-key>": "<actual-Cognito-username>"
  }
}
```

This is an illustrative schema, not a deployable provider configuration. Each
profile has one exact metadata repository and a fixed application/environment
scope. Multiple profiles may share an organisation/environment; allocation
requests must explicitly select `allocation_policy_refs` when otherwise
ambiguous. A policy identifier cannot confer an organisation grant. Authorised
allocation creates a quarantined binding, and an administrator must independently
grant exact composite scope access.

The document is private and may contain native actor usernames. Do not place it
in public web assets, Console helper context, logs or an application repository.
Validate it before upload. Canonicalize its bytes, compute SHA256, and upload
create-only to the existing private versioned manifest bucket under
`approved-platform/onboarding/<sha256>.json`. Pin all four deployment values:

- `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_BUCKET`
- `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY`
- `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION`
- `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256`

The bucket must equal the independently configured
`AIGP_CONSOLE_MANIFEST_BUCKET`. There is no unversioned/latest fallback.
Missing fields, altered bytes, duplicate JSON keys, unexpected schema fields,
null object versions, wrong bucket/key/version and oversized documents fail
closed. The hosted API and worker use factory
`aigp_console_api.providers.aws.platform_onboarding:configure`.

Grant only version-specific reads of this approved prefix to the API and
worker. Native current-identity validation also requires `cognito-idp:AdminGetUser`
and `cognito-idp:AdminListGroupsForUser` on the exact existing shared user-pool
ARN. It does not require any Cognito mutation. Retain the existing issuer/client,
tenant mapping and private versioned authorisation document.

The current-principal adapter independently reads the exact configured native
username, checks enabled/confirmed status, hashes its actual `sub` with the
approved issuer/tenant, and re-reads group membership before grant issuance and
each catalogue mutation. It re-evaluates the deployment's current explicit
group/action/scope mappings and optional policy authorizer. Removed group
membership, disabled users and altered native identity fail closed. Usernames
are a private locator, not authority. Recovery datastore reads use the currently
configured service identity and do not revive an expired human mutation grant.

The portable execution-authority interface also accepts service/workload
principals when an approved current-attestation and scoped-grant resolver supplies
them. Controlled tests separate human approval from workload execution and prove
workload revocation/cross-application denial. The default hosted Console token
resolver and this Cognito composition currently support human users only:
client-credentials configuration or an enabled OAuth client is not a current
workload authorization grant. Native workload onboarding requires a separately
reviewed ingress authentication/attestation adapter and exact deployment-owned
workload grants. No native machine-to-machine acceptance is claimed here.

## Optional native Lambda infrastructure observations

The AWS composition accepts an additional optional `lambda_runtime_bindings`
array. Every binding must match an approved profile's exact application,
environment and composite scope. A binding identifies `binding_ref`,
`qualified_function_arn`, `code_sha256`, `configuration_digest`, `owner_ref`,
`freshness_seconds` and `metric_window_seconds`. The ARN must name an immutable
published numeric function version; aliases, `$LATEST` and unqualified functions
are rejected. Use actual native values, not template guesses.

`GET {prefix}/runtime-observations` requires `onboarding:read`, `health:read`
and `observability:read` in the exact composite scope. Before any native request,
it filters the deployment-approved inventory. The adapter reads qualified
function configuration and current base-function ownership tags
`aigp:application_ref`, `aigp:environment` and `aigp:scope_ref`. Both independent
resource/version/code checks and tags must match. Tags supplement approved
ownership; they never grant access. Raw environment variables, credentials and
native error text are never returned.

`infrastructure_status=ready` means Lambda reports Active/Successful on the
exact version. It does not mean a continuously running process or a successful
business journey. `ordinary_traffic_verified` remains false. The adapter performs
no Lambda invocation, mutation, log payload query or inferred billing.

After ownership/version checks, bounded version-specific CloudWatch queries
read invocations, errors and five-minute duration p95 measurements. Each value
carries its timestamp, window, unit, statistic and source. Missing periods or
partial native replies remain partial; absent measurements are unavailable,
not zero. Five-minute p95 values are not averaged into a made-up hourly p95.
Native read IAM is separately scoped to approved function/base-function ARNs;
CloudWatch's provider API and bounded queries remain distinct from application
authorization. Exact native service reads and workload traffic still require
separate acceptance evidence.

## API journey

1. Read authorised allocation policies. Allocate with the exact organisation,
   owner/source/classification, environments and selected `allocation_policy_refs`.
   Allocation atomically embeds public workspace display/use-case/owner labels
   in each exact environment binding. Composite readers can read
   `{prefix}/workspace-metadata` without organisation-directory or source access.
   These labels cannot confer grants; inherited control refresh preserves them.
2. After exact composite scope grants exist, read
   `GET /v1/onboarding/applications/{application}/environments/{environment}/registration-profile`.
   This exposes only that application's approved registration profile, never
   private actor lookups.
3. Send a normal mutation envelope to `POST {prefix}/registration-inputs` with
   `payload.service_refs` selecting approved services. This requires
   `onboarding:plan` and `registry:register`. It persists exact immutable metadata
   bytes and returns a `RegistrationInput` containing a typed bootstrap subject.
4. Create `POST {prefix}/plans` with purpose `bootstrap` and the returned subject.
   Review service handles, entry/configuration digests, ownership, exact scope,
   effects, freshness and catalogue-only verification coverage.
5. Approve and apply through the existing guarded endpoints. Approval needs
   `onboarding:approve` and `registry:register`; apply needs `onboarding:apply`
   and `registry:register`, with current native group grants rechecked by the
   worker. Normal revision and idempotency rules apply.
6. Read operation status/events. Independent read-back must pass before each
   owned entry becomes verified. `GET {prefix}/registered-services` requires
   `onboarding:read` and `registry:read`, with bounded signed cursor paging.
7. The application remains quarantined until a separately approved provider
   activation plan verifies actual traffic boundaries and end-to-end behavior.

The registration adapter cannot remove/replace shared infrastructure, issue
identity grants, activate admission, perform workload deployment or implement
budget/model substitution. Desired changes to an existing different catalogue
entry require a separately reviewed owner update. Uncertain outcomes reconcile
the exact original entry; the worker never starts another resource as recovery.

## Validation

Controlled tests register two exact application/environment scopes sharing
service handles, prove separate entries and target fences, preserve quarantine,
reject another application's artifact or service, reject ambiguous allocation,
check idempotency, and revoke current authority before dispatch. Native
acceptance must separately run the authenticated allocation/plan/approval/apply
journey against the deployed DynamoDB/S3 and actual Cognito groups and capture
read-back receipts. These tests do not certify deployed workloads, Temporal,
gateway enforcement, provider-native cost or ordinary application traffic.
