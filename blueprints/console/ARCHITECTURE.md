# Console architecture

[Editable Draw.io source](architecture.drawio) ·
[Rendered SVG](architecture.svg) ·
[Rendered PNG](architecture.png)

![AIGP Console AWS architecture](architecture.svg)

```text
Browser
  |
  | OIDC authorization code + PKCE
  v
CloudFront + private S3 origin
  |
  v
API Gateway JWT authorizer
  |
  v
AIGP Console API
  |-- Identity normalization and resource authorization
  |-- Control use cases
  |-- Build use cases and CI projection
  |-- Execute use cases and operational projection
  |
  +--> Runtime SDK owners
  +--> Delivery SDK owners
  +--> Testing SDK owners
  |
  +--> DynamoDB projection state
  +--> S3 immutable manifests/evidence
  +--> EventBridge + SQS durable CI/CD work requests
  +--> CloudWatch metrics (optional runtime-observation reads)
```

Control is authoritative. Build receives an immutable effective-profile
reference and digest and cannot mutate it. Build emits a signed CI candidate.
Execute consumes that exact candidate and never rebuilds it.

The process-local routing circuit breaker remains responsible for fast runtime
protection. The Console operates only on durable, expiring, authorized fleet
overrides and aggregated breaker snapshots.

## Data ownership

The Console stores drafts, bounded job projections, navigation indexes, and
resilience overrides. Registry, identity, policy, CI/CD, health, telemetry,
review, and deployment systems remain authoritative for their own data.

## Deployment

The reference deployment uses:

- CloudFront and a private S3 origin for static assets;
- API Gateway HTTP API with JWT authorization;
- arm64 Lambda for the composition API;
- DynamoDB on-demand state with point-in-time recovery;
- KMS-encrypted versioned S3 manifests;
- EventBridge, an encrypted work queue, and an encrypted dead-letter queue;
- CloudWatch log groups (including access logs), alarms, and strict response
  headers. No template enables X-Ray tracing, and the API role has no X-Ray or
  CloudTrail read permissions.

The Lambda is not placed in a default VPC. An adopter may provide a private
network profile when required by its downstream providers.

## Hosted execution boundary

The API process performs bounded reads, validation, and command acceptance.
CI and CD remain asynchronous:

```text
Console command
  -> authorize exact action + scope
  -> persist idempotent job projection
  -> EventBridge event
  -> encrypted SQS work queue
  -> adopter dispatcher
  -> existing CodeBuild / CodePipeline / PromotionCoordinator
  -> projection and evidence events
  -> Console read model
```

Target (plan CTL-3, BLD-1, EXE-1): CI runs in Build (gates, evals in prod,
security checks, IAM analysis, package and sign) and CD runs in Execution (the
per-stage hook-up flow and promotion). Control defines the CI and CD baseline
at the hub; spokes may add or tighten steps but never remove one. See the
[platform planes page](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

Local development may use deterministic in-process adapters, but labels their
candidate signature as development-only. Hosted mode never maps a successful
HTTP response to a successful CI or deployment outcome.

The Lambda adapter strips the configured API Gateway stage prefix before ASGI
routing. CloudFront preserves API-origin 403/404 responses rather than
rewriting them into the SPA document, so authorization and route failures
remain typed API responses.

## Application extension boundary

An adopter supplies an optional Lambda layer and projection factory. The layer
contains data-only scopes, Control references, system manifests, and bounded
read projections. It contains no credentials and receives no direct provider
client. The generic stack accepts the layer ARN and factory reference as
parameters; removing them yields a product-neutral, API-only Console.
