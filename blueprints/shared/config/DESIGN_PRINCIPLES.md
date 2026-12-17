# Design Principles

## 1. Foundation, not policy

`agentic_harness.shared.config` provides the *means* to define and load configuration — a
strict base type, an AWS environment model, and loading primitives. Each
capability owns its feature schema. Config holds no application's selected
posture or resource values; consumers compose owner-local schemas and choose
their own defaults and YAML values.

## 2. Config is mutable; value objects are frozen

`agentic_harness.shared.contracts.ImmutableSchema` is for frozen value objects. Config is
different: sections are built from YAML then overridden from the environment in
place, so `ConfigModel` is mutable with validate-on-assignment. Keeping the two
bases distinct lets each carry the right posture.

## 3. Sensitive values never come from YAML

Credentials and secrets come only from the environment, a profile, the default
credential chain, or Secrets Manager — never the YAML file. `resolve_aws_environment`
and `resolve_secret` encode that precedence so every app applies it the same way.

## 4. Optional input may degrade; required posture fails closed

Optional local configuration may yield `{}` + a warning. Required deployment
configuration uses `load_yaml(..., required=True)` and raises on missing,
malformed, or non-object content. Unknown fields are forbidden. Missing ambient
credentials still set `credentials_available=False`, and a Secrets Manager
error may use an explicitly configured environment fallback.

## 5. Declarative env overrides

Instead of hand-rolled `if os.environ.get(...)` blocks per field, overrides are a
`{env_var: target}` mapping applied in one call. One `env_bool` parser means every
boolean toggle is interpreted identically across the platform.

## 6. Explicit region, shared shape

`AwsEnvironment` gives the platform one typed notion of the AWS environment. Even
where a package still takes a bare `region: str`, that string is
`AwsEnvironment.region` — so adopting the object later is non-breaking.

## 7. Importing never touches AWS

boto3 is imported lazily inside `credentials` and `secrets`. Importing
`agentic_harness.shared.config` — to declare a `ConfigModel`, load YAML, or resolve paths — is
free and side-effect-free. A `client_factory` seam lets tests inject fakes.

## 8. Depend only on contracts

The sole dependency is `agentic_harness.shared.contracts` (schema conventions). This library
never imports a service package (`inference`, `deployment`, ...) or any
application code — it is a leaf just above contracts, so everything can build on
it without a cycle.

## 9. Generated references have owners and provenance

Application YAML expresses intended posture; deployment-reference YAML records
the currently discovered non-secret resources. Every reference belongs to one
named deployment source whose complete projection is replaced on refresh.
Flattened references are derived, never manually maintained, and are bound to
their run, Region, account, source fingerprint, and content digest. This keeps a
consumer from silently inheriting stale ARNs left behind by an older deployment.
