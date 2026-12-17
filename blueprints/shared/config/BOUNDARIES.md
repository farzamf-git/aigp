# Boundaries

## Certification boundary

Config owns its declarative manifest and the consumer-side proof of its
Contracts dependency. The Testing capability owns execution and evidence;
applications own settings/adoption probes. Registration must not read
credentials, generated environment state, or application configuration, and
runtime Config modules must not import `agentic_harness_testing`.

## Depends on

- `agentic-contracts` — schema conventions (config models share the platform's
  strictness/validation posture).
- The Python standard library.
- `pyyaml` at runtime (imported inside `load_yaml`).
- `boto3` at runtime for `credentials` + `secrets` (imported lazily).

## Must NOT depend on

- Any application package (`app`, `agentic`, `configs`, `deploy`, `ops`,
  `scripts`, `tools`, `utils`).
- Any service package (`agentic_harness.execution.inference`, `agentic_harness_delivery.deployment`,
  `agentic_harness.governance.guardrails`, `agentic_harness.control_plane.registry`, ...). Those depend on *this*.

A repository boundary test (`tests/unit/test_repository_architecture.py`)
enforces the no-application-imports rule.

## Owns

- `ConfigModel` — the config base type.
- `AwsEnvironment` — the shared AWS account/region/credentials model, and
  `resolve_aws_environment` to populate it.
- The loading toolkit: `load_yaml`, `build_section`, `apply_env_overrides`,
  `env_bool`, `resolve_secret`, `ProjectPaths`, `resolve_under`, `cached_loader`.
- The generated non-secret infrastructure-reference schema, source ownership,
  digest/provenance validation, atomic persistence, and environment overlay.

## Does NOT own

- Feature-specific settings. Identity, Observability, Prompts, Gateway, Routing,
  Runtime, Evaluation, delivery, and other capabilities own their `config.py`
  models and depend only on Config primitives.
- Any application's selected defaults, resource names, validation posture, or
  `config.yaml` values. Consumer sections inherit and compose owner-local bases.
- Discovery of application-specific AWS resources. The consumer deployment
  supplies live outputs; `agentic-config` validates and stores the projection.
- The assembly of a specific `Settings` object — the app's `_load_settings`
  wires its sections using these primitives.
- Client construction with app-specific retry config — an app passes a
  `client_factory` (e.g. its shared boto3 factory) to `resolve_secret`.

## Consumed by

- The application: `src/example_application/configs/settings.py` composes owner-local feature bases,
  derives its `ProjectPaths`, loads YAML,
  resolves the AWS environment + API-key secret, and applies env overrides via
  this toolkit, while keeping its schema + `get_settings`/`get_bedrock_client`/
  `get_request_metadata` public API.
- (Scope B, follow-up) the service packages, which will accept `AwsEnvironment`
  in place of a bare region string.
