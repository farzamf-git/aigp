# Boundaries

## Owned by Registry

- Generic records, lifecycle vocabulary, and local catalog.
- Typed agent, MCP, skill, gateway, API, model-target, and custom manifests.
- Extensible registration profiles and all-or-nothing batch admission.
- GA AWS Agent Registry control/data-plane adapters and SDK projection.
- Revision, approval submission, synchronization, curation, deletion, search,
  browse, batch retrieval, deterministic fallback, cache TTL, and invalidation.
- Portable Registry configuration.
- Payload-free target evidence through injected hooks.

## Owned elsewhere

| Concern | Owner |
|---|---|
| Which consumer agents, tools, APIs, and models exist | consumer composition |
| API, MCP, tool, A2A, and output schemas | Contracts |
| Authentication, principal propagation, and authorization | Identity / Policies / Gateway |
| Route scoring, failover, and invocation | Routing / Gateway |
| Prompt content and guardrail behavior | Prompts / Guardrails |
| Logs, traces, metrics, and sinks | Observability |
| Health decisions and evaluation execution | Health / Evaluation |
| Secrets, credentials, and provider identities | Identity / deployment |

Registry describes requirements and candidates. It does not infer that a
discoverable target is authorized, healthy, affordable, or suitable.

## Dependency direction

`core ← registration/discovery/governance ← ports ← providers/integrations`

The reusable package may import Config and Contracts abstractions, Identity's
public target-requirement model, and Prompt Management's public reference
catalog. It must not import application packages or concrete authorization,
observability, routing, or invocation implementations.

## Certification ownership

Registry owns reusable local, architecture, contract, and minimal managed
record-lifecycle proofs. The consuming application owns its concrete target
catalog and adoption assertions. Deployment/IAM own live resource planning and
cleanup, while the Testing capability owns execution and evidence retention.
Registry certification never upgrades a discoverable record into an authorized,
healthy, affordable, or routable target.
