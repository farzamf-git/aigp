# Best Practices

## Certification

- Keep the manifest independent of credentials, generated references, and
  application settings.
- Let Config's contract probe own and prove the `config -> contracts`
  dependency; do not declare reverse provider edges.
- Run certification through injected Testing capability adapters; never import
  `agentic_harness_testing` from Config runtime code.

## Subclass `ConfigModel` for config sections

Declare config sections as `ConfigModel` subclasses so they share the platform's
strict, validate-on-assignment, unknown-field-rejecting posture. Reserve
`agentic_harness.shared.contracts.ImmutableSchema` for frozen value objects, not config.

## Import feature settings from their owner

Use `agentic_harness.control_plane.gateway.config.BaseGatewayConfig`,
`agentic_harness.execution.runtime.agentcore.configuration.BaseAgentCoreRuntimeConfig`,
`agentic_harness.execution.memory.config.BaseMemoryConfig`, and the other owner-local bases.
Override defaults in the application subclass:

```python
class ConsumerAgentCoreRuntimeConfig(BaseAgentCoreRuntimeConfig):
    execution: str = "agentcore"
```

Do not change reusable defaults to express one application's deployment policy.

## Keep sensitive values out of YAML

Put only non-sensitive routing in YAML (region, ARNs, bucket names). Resolve
credentials via `resolve_aws_environment` and secrets via `resolve_secret` — both
encode the "env/profile/chain/Secrets Manager, never YAML" precedence.

Generated infrastructure references are a separate YAML artifact, not
application policy. Write them with `persist_infrastructure_references`, one
complete source projection at a time. Never append arbitrary values or hand-edit
the flattened projection. The writer removes no-longer-emitted and superseded
keys, rejects credential/secret material, records account/region/run provenance,
and content-binds the projection with a digest.

The generated file is environment/run state and must be gitignored. Commit the
schema, loader, and deployment junctions—not account-specific values. CI/CD or
the deployment operator regenerates it from current outputs.

For managed runtimes that impose a small environment-variable count, encode the
validated projection with `encode_runtime_reference_bundle` and pass only
`AGENTIC_INFRASTRUCTURE_REFERENCES_BUNDLE`. Decode it before settings are built.
Do not solve the limit by dropping required controls, copying generated values
into application YAML, or storing a secret value in the bundle. Keep
boot-critical process selection, immutable release identity, and telemetry
activation as explicit variables so operators can inspect them independently.

## Let model defaults be the single source of truth

Use `build_section(ApplicationModel, data.get("section"))` and let the inherited
application model fill anything absent. Do not repeat fallback values at the
loader call site. Commit explicit YAML values when operators should be able to
see and change the deployed posture without reading Python.

## Prefer declarative env overrides

Express deploy-time overrides as a mapping and apply them in one call:

```python
apply_env_overrides(temporal, {
    "TEMPORAL_ADDRESS": "address",
    "TEMPORAL_TLS_ENABLED": ("tls_enabled", env_bool),
})
```

Use `env_bool` for every boolean toggle so truthy parsing is consistent.

## Resolve paths against a root, not cwd

Derive roots once with `ProjectPaths.from_config_dir(Path(__file__).parent)` and
turn config-supplied paths absolute with `resolve_under(root, value)` so they work
regardless of where the process is launched.

## Pass your own client factory to `resolve_secret`

If your app has a shared boto3 factory (retry/region config), pass it as
`client_factory` so secret reads use the same client behavior as the rest of the
app. Otherwise a plain lazily-built client is used.

## Memoize settings with `cached_loader`

Wrap your `_load_settings` in `cached_loader` to get a singleton getter plus a
`clear` for tests. Clear the cache in tests that set environment variables before
asserting on a freshly loaded settings object.

## Make optional and required input explicit

Check `AwsEnvironment.credentials_available` before making AWS calls so local dev
and CI (no credentials) can select an explicit local adapter. Use optional YAML
fallback only for genuinely optional input; application posture and deployment
manifests should use `required=True` and fail closed.

## Production agent operating patterns

- Inherit `agentic_harness.shared.prompts.config.BasePromptGovernanceConfig` for portable
  prompt-quality settings and let each application choose workload-specific
  token/directive limits.
- Keep deterministic orchestration as the safe reusable default; make
  model-planned execution an explicit application choice.
- When fields have cross-field validation, apply prerequisite overrides first
  (for example the S3 bucket before the `s3` backend), or construct one validated
  replacement object. Invalid intermediate states should fail.
