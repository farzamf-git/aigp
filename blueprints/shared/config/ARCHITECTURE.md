# Architecture

`agentic-config` is a small foundation of independent pieces: a config base type,
a shared AWS environment model, and a handful of loading primitives. It sits just
above `agentic-contracts` and below every service package and application.

## Certification architecture

The declarative manifest under `certification/` fingerprints Config and names
local, architecture, and contract adapters. Its contract probe depends on the
Contracts contract probe and owns the `config -> contracts` proof. The Testing
capability executes the adapters externally; Config does not import it or load
application/deployment state during registration.

```
agentic_harness.shared.config/
├── models.py       ConfigModel ownership surface
├── aws.py          AwsEnvironment + ambient credential discovery
├── loading/
│   ├── yaml.py         load_yaml, build_section
│   ├── environment.py  apply_env_overrides, env_bool
│   └── cache.py        cached_loader
├── base.py         compatibility surface for models/AWS types
├── features.py     compatibility catalog + canonical HITL settings contract
├── loader.py       compatibility surface
├── credentials.py  compatibility implementation for AWS discovery
├── env.py          compatibility surface
├── secrets.py      resolve_secret (Secrets Manager + env fallback)
├── paths.py        ProjectPaths, resolve_under
├── cache.py        cached_loader (memoized singleton accessor)
├── references.py   generated infrastructure-reference schema, ownership + overlay
└── __init__.py     curated public surface
```

## Layering

```
agentic_harness.shared.contracts       schema conventions (ImmutableSchema)
        ▲
agentic_harness.shared.config          config base + AwsEnvironment + loading toolkit  (this library)
        ▲
   ┌────┴───────────────┬───────────────┐
platform packages     application src/example_application/configs/   (compose ConfigModel + use the toolkit)
```

The feature hierarchy is:

```text
agentic_harness.control_plane.gateway.config.BaseGatewayConfig      reusable mechanism + constraints
                       ▲
Consumer GatewayConfig / AgentCoreRuntimeConfig / ... application posture
                       ▲
Settings(ConfigModel)                        application root/composition
                       ▲
src/example_application/configs/config.yaml                           deployed values
```

The reusable layer owns fields, constraints, and cross-application semantics.
The application subclass owns defaults such as `enabled=True`,
`policy_engine_mode="ENFORCE"`, or `backend="dynamodb"`. YAML is the final
non-sensitive deployment configuration.

`BaseHitlConfig` is the intentional exception to owner-local feature settings:
the Config capability owns its cross-cutting lease, queue, authentication-freshness,
and stream bounds. SSE connection segments are not tied to a provider-specific
ceiling: the adopting application declares its transport timeout, and validation
keeps each segment below both that timeout and the authentication-age deadline.
`agentic_harness.governance.hitl.config` only preserves the historical import.

## Config vs schema

`agentic_harness.shared.contracts` owns value-object conventions (`ImmutableSchema` — frozen,
`extra="forbid"`). `agentic_harness.shared.config.ConfigModel` is the *config* counterpart:
**mutable** (config sections are built from YAML then overridden from the
environment in place), validate-on-assignment (so an env override is coerced and
checked), and `extra="forbid"` so stale or misspelled deployment controls do not
silently disappear.

## AwsEnvironment

The shared "which account/region/credentials" object. `resolve_aws_environment`
probes env-var keys → named profile → default credential chain and records
`credentials_available`, so a caller can skip AWS calls in local dev/tests rather
than failing on first use. `AWS_REGION`/`AWS_DEFAULT_REGION` override the passed
region. An application's richer AWS config composes/derives from this and layers
its own non-sensitive fields. Resolved key material is excluded from model
serialization and representation.

## Loading toolkit

- `load_yaml` — optional YAML may use `{}` + warning; `required=True` raises for
  missing, malformed, or non-object content.
- `build_section(model, data, **overrides)` — map a YAML section onto a config
  model, letting field defaults fill the rest; explicit overrides win.
- `apply_env_overrides(target, mapping)` — declarative in-place overrides;
  `mapping` is `{env_var: "attr"}` or `{env_var: ("attr", caster)}`. `env_bool`
  is the shared `1/true/yes/on` parser used as the caster for toggles.
- `resolve_secret(secret_id, region, env_var=, client_factory=)` — Secrets
  Manager with an env fallback; any SM error degrades to the env value.
- `ProjectPaths` / `resolve_under` — derive repo/config/assets roots and resolve
  a possibly-relative path against a root regardless of cwd.
- `cached_loader(loader)` → `(getter, clear)` — memoized singleton with a clear
  for tests that mutate the environment.
- `persist_infrastructure_references` — atomically replaces one deployment
  source's complete projection, removes superseded ownership, flattens the
  current references, and binds them to account/region/run provenance with a
  SHA-256 digest.
- `load_infrastructure_references` / `apply_reference_overlay` — validate the
  manifest before exposing non-secret deployed values as environment overrides.
  Old `runtime-environment.json` files are read-only compatible; new artifacts
  use `infrastructure-references.yaml`.
- `encode_runtime_reference_bundle` / `apply_runtime_reference_bundle` —
  compress the same validated, digest-bound non-secret projection into one
  managed-runtime environment value and restore it before settings loading.

boto3 is imported lazily inside `credentials`/`secrets`; importing the package
never touches AWS.

## The call stack

These are standalone helpers (no orchestrating main); a host wires them together.
The ones other capabilities call most:

```text
as_region(value) -> str
├─ [isinstance(value, AwsEnvironment)] -> value.region
└─ else -> value                                         # already a region string

resolve_secret(secret_id, region, *, env_var=None, client_factory=None) -> str | None
├─ [secret_id]:
│  └─ try: client = client_factory(region) if supplied; otherwise boto3.client("secretsmanager", region_name=region)
│     ├─ resp = client.get_secret_value(SecretId=secret_id)
│     ├─ [resp["SecretString"]] -> return secret
│     └─ except Exception -> logger.warning(...)          # degrade to env, never raises
├─ [env_var] -> return os.environ.get(env_var)
└─ return None                                            # precedence: SM > env_var > None

resolve_aws_environment(region="us-east-1", ...) -> AwsEnvironment
├─ AWS_REGION / AWS_DEFAULT_REGION override region
├─ [access_key and secret_key]        -> credentials_available = True
├─ elif [AWS_PROFILE]                  -> boto3.Session(profile).get_credentials()   # probe, never raises
├─ else                                -> default chain get_frozen_credentials()
└─ AwsEnvironment(..., credentials_available)            # lets callers skip AWS in dev/tests

# loading toolkit
load_yaml(path, required=False)  # optional fallback; required files fail closed
build_section(model, data, **overrides)   # overrides win over YAML; pydantic ValidationError propagates
apply_env_overrides(target, {env: attr | (attr, caster)})   # in-place setattr; env_bool is the toggle caster
cached_loader(loader) -> (getter, clear)  # lru_cache(maxsize=1) memoized singleton + cache_clear
```
