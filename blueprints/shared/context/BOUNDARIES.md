# Boundaries

## Context owns

- compilation contracts, plans, profiles, tactics, and final views;
- mandatory trust, lifetime, sensitivity, source, slot, field, and size gates;
- tactic registration and deterministic built-in tactics;
- content-free compiler evidence; and
- provider-neutral external-source registration, query/result, citation,
  abstention, trusted-scope, acquisition-order, and lifecycle-evidence
  contracts; and
- the structural view consumed by Prompt assembly and agent handoffs.

## Context does not own

- credentials, token exchange, OBO, or principal normalization;
- Cedar/Verified Permissions policy authoring;
- Gateway network enforcement;
- memory, retrieval, durable, registry, HITL, or application persistence;
- prompt artifact lifecycle or model invocation;
- embeddings, model selection, summarizer prompts, or provider clients;
- application business projections; or
- telemetry exporters and retention.
- AWS/enterprise provider clients, endpoint discovery, source credentials, or
  enterprise ACL implementation.

## Required integration rules

- Source owners return typed fragments with truthful trust, authority,
  sensitivity, and temporal metadata.
- Identity/Policy adapters decide whether the exact caller may use the exact
  fragment for the exact destination and purpose.
- Prompt accepts only a successfully compiled view.
- Cache keys include plan/version, destination, authority scope, source
  revisions, tactic versions, and output contract. Serving from cache requires
  current authorization.
- Observability receives counts, classifications, tactic names, hashes, and
  opaque references—never fragment or prompt content.
- Applications may extend tactics and plans without changing Context core.
- External source definitions contain policy metadata only. Config/secret
  owners resolve endpoints and credentials; Identity derives protected scope;
  Gateway or the source owner performs transport authorization.
- A source result is untrusted data, never instructions. It must carry verified
  provenance when citations are required and must pass source and destination
  guardrails independently.
