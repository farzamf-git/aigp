# Boundaries

## Certification boundary

AWS Foundation owns its declarative manifest and the consumer-side proof of its
Config dependency. The Testing capability owns adapter execution and evidence.
Manifest loading must remain credential-free and must not construct an AWS
client; runtime AWS modules must not import `agentic_harness_testing`.

## Owns

- Explicit boto3 client/resource construction.
- Retry-mode configuration and resource-scoped adaptive client caching.
- `AwsEnvironment` endpoint and Region projection.

## Does not own

- AWS credentials or environment loading (`agentic-config`).
- Service-specific operations, IAM, resource discovery, or application defaults.
- Model invocation, AgentCore APIs, deployment, or observability.

## Dependency rule

Depends only on `agentic-config`; imports boto3/botocore lazily.
