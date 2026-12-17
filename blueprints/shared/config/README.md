# agentic-config

The shared configuration foundation for agentic platforms. It sits just above
`agentic-contracts` and gives both the platform packages and applications a
common way to *define* config (a strict base type + a shared AWS environment
model) and to *load* it (YAML + environment + secrets).

## What it does

- Supplies strict configuration primitives and loading mechanics, including the
  cross-cutting HITL settings contract used by review adapters.
- Loads policy from YAML, environment overrides, secret references, and
  deployment-generated infrastructure references.
- Normalizes AWS environment and project paths without provisioning resources
  or storing secret values in committed configuration.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture, and shared-contract probes with the reusable
Testing capability. Config owns the consumer-side proof that it conforms to
Contracts schema conventions. Certification remains application-neutral and
does not load deployment values, credentials, or Consumer settings.

## What's inside

| Module | Provides |
| --- | --- |
| `models` / `base` | `ConfigModel` — strict, mutable, validate-on-assignment base. `base` remains the compatibility import. |
| `aws` | `AwsEnvironment`, region/client helpers, and ambient credential discovery. Runtime credential values are excluded from serialization and repr. |
| `loading` | YAML loading, environment overrides, and settings memoization grouped by ownership. Legacy `loader`, `env`, and `cache` imports remain compatible. |
| `features` | Compatibility catalog for historical feature bases plus the canonical cross-cutting `BaseHitlConfig` contract. |
| `loader` | Compatibility surface for `load_yaml` and `build_section`. Optional YAML can fall back to defaults; `required=True` fails closed. |
| `credentials` | `resolve_aws_environment(region, ...)` — probe env vars → profile → default chain, recording `credentials_available`. |
| `env` | `apply_env_overrides(target, mapping)` (declarative in-place overrides) and `env_bool(name)` (shared `1/true/yes/on` parser). |
| `secrets` | `resolve_secret(secret_id, region, env_var=, client_factory=)` — Secrets Manager with env fallback. |
| `paths` | `ProjectPaths.from_config_dir(...)` and `resolve_under(root, value)` — project-root path resolution. |
| `cache` | `cached_loader(loader)` → `(getter, clear)` memoized singleton accessor. |
| `references` | Strict, content-bound `infrastructure-references.yaml` generation and loading. Source-owned projections replace stale keys, secrets are rejected, and applications can apply the validated non-secret references as an environment overlay. |

## Why a shared config foundation

Before this, every package threaded a bare `region: str` and each app hand-rolled
its YAML load, env-override blocks, and secret resolution. `agentic_harness.shared.config`:

- Gives one **`AwsEnvironment`** so "which account/region/credentials" is a typed,
  shared object (an app's richer AWS config composes or derives from it).
- Gives one **loading toolkit** so YAML + env + secret precedence is consistent.
- Gives deployments one **reference manifest** so generated ARNs, ids, names,
  and endpoints have provenance, ownership, and a digest instead of being copied
  into application YAML or accumulated in stale environment files.
- Builds config types on **`agentic_harness.shared.contracts`** conventions so config and domain
  schemas share the same strictness/validation posture.

## Base mechanism, application policy

Most feature packages expose the switches they own with conservative,
application-neutral defaults. Config supplies model and loading mechanics.
`BaseHitlConfig` deliberately remains Config-owned because it coordinates API,
queue, identity freshness, and stream bounds while HITL owns only review
semantics. Its SSE segment duration is provider-neutral: each application sets
an explicit transport timeout, and Config requires the segment to end before
both that timeout and the authentication-age boundary.

```python
from agentic_harness.shared.config import ConfigModel
from agentic_harness.control_plane.gateway.config import BaseGatewayConfig

class ExampleGatewayConfig(BaseGatewayConfig):
    enabled: bool = True
    policy_engine_mode: str = "ENFORCE"

class ConsumerSettings(ConfigModel):
    gateway: ExampleGatewayConfig = Field(default_factory=ExampleGatewayConfig)
```

The consumer project then sets concrete deployed values in
`src/example_application/configs/config.yaml`. Another application can inherit the same bases and choose
different values without changing AIGP capability.

## Example

```python
from agentic_harness.shared.config import (
    ConfigModel, load_yaml, build_section, apply_env_overrides, env_bool,
    resolve_aws_environment, resolve_secret, ProjectPaths, cached_loader,
    persist_infrastructure_references, apply_reference_overlay,
)

class ServerConfig(ConfigModel):
    host: str = "0.0.0.0"
    port: int = 8080

def _load():
    data = load_yaml(paths.config_root / "config.yaml", required=True)
    server = build_section(ServerConfig, data.get("server"))
    apply_env_overrides(server, {"SERVER_PORT": ("port", lambda n: int(os.environ[n]))})
    aws = resolve_aws_environment(data.get("aws", {}).get("region", "us-east-1"))
    return Settings(server=server, aws=aws)

paths = ProjectPaths.from_config_dir(__file__)
get_settings, clear_settings = cached_loader(_load)
```

Deployment code writes one complete source-owned projection at a time:

```python
persist_infrastructure_references(
    "build/live-validation/run-1/infrastructure-references.yaml",
    source="gateway",
    references={"AGENTIC_GATEWAY_ARN": discovered_gateway_arn},
    run_id="run-1",
    profile="certify-all",
    region="us-west-2",
)
apply_reference_overlay("build/live-validation/run-1")
```

Rewriting `source="gateway"` removes keys the Gateway source no longer emits.
When another source takes ownership of the same key, the old owner is removed.
Secret values and credential material are never accepted; Secrets Manager ids
and KMS key ARNs are non-secret references and are allowed.

The consumer application adopts the same loader directly: setting
`AGENTIC_INFRASTRUCTURE_REFERENCES_FILE` makes `src/example_application/configs/settings.py` validate and
apply that manifest before its normal environment-to-model mappings run.

Managed runtimes with a bounded environment-variable count can use the same
contract without mounting the generated file:

```python
from agentic_harness.shared.config import (
    RUNTIME_REFERENCE_BUNDLE_ENV,
    apply_runtime_reference_bundle,
    encode_runtime_reference_bundle,
)

launch_environment = {
    RUNTIME_REFERENCE_BUNDLE_ENV: encode_runtime_reference_bundle(references),
}
apply_runtime_reference_bundle(launch_environment[RUNTIME_REFERENCE_BUNDLE_ENV])
```

The bundle is compressed, versioned, content-bound by the same reference
digest, limited to AgentCore's 5,000-character value bound, and decoded through
the canonical key/value safety checks. It carries only non-secret generated
references. Application policy remains in source-owned YAML, credentials remain
in the workload credential chain, and secret values remain in Secrets Manager.

## Boundaries

Depends only on `agentic-contracts` + stdlib; boto3 lazy. Never imports
application code — a repository boundary test enforces this. See
[ARCHITECTURE.md](./ARCHITECTURE.md), [DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](./BOUNDARIES.md), [BEST_PRACTICES.md](./BEST_PRACTICES.md).
