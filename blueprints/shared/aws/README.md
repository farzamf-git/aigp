# Agentic AWS Foundation

Explicit AWS SDK client/resource construction shared by AIGP capabilities.

Target (plan SIM-1): planned merge into `shared/config` (v27, SIM-1 PR 7); the
client builders move and the old import path gets a deprecation entry. Today
the package stands alone as described below. See [platform planes](../../../docs/platform-planes.html), [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Builds cached boto3 clients and resources from `AwsEnvironment`.
- Uses standard retry by default and requires a resource-specific scope before
  enabling adaptive retry.
- Preserves custom endpoint routing for local and private-service testing.
- Keeps credential discovery, feature policy, and service-specific APIs with
  their owning packages.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture, and shared-contract probes with the reusable
Testing capability. AWS Foundation owns the consumer-side proof for its
`AwsEnvironment` integration with Config. These probes use injected adapters;
registration itself performs no AWS call and requires no credentials.

This is a shared foundation, not an application service locator. Consumers pass
their environment explicitly and use service-specific wrappers in their owning
capability.

See [ARCHITECTURE.md](ARCHITECTURE.md), [BOUNDARIES.md](BOUNDARIES.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
