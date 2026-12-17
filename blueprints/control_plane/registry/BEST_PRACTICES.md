# Best practices

## Registration

- Use typed manifests and a named admission profile; never publish raw SDK
  dictionaries from application code.
- Derive MCP/API/tool definitions from the Contracts capability so Registry
  advertisements cannot drift from executable interfaces.
- Use Identity's `TargetIdentityRequirements`; do not create consumer-local
  identity requirement dictionaries.
- Validate every model `prompt_ref` with a Prompt Management reference catalog
  before applying any Registry mutation.
- Require owner, environment, classification, identity, contract, telemetry,
  audit, health, and policy metadata in production profiles.
- Validate an entire topology before the first provider write.
- Update existing records as revisions. Submit drafts and use explicit curation
  unless a deliberately scoped development Registry uses auto-approval.
- Keep credentials in AgentCore credential providers or IAM roles; store only
  opaque provider references in descriptors.
- Use KMS encryption, IAM or validated JWT discovery authorization, least
  privilege, tags, and organization auto-detection only when intentionally
  configured.

## Discovery

- Pass the Registry ID to data-plane APIs, not only its display name.
- Prefer exact-name discovery for deterministic dependencies; use semantic
  capability search for genuinely dynamic selection.
- Send only service-supported filters to AWS and evaluate application metadata
  locally without treating it as authorization.
- Keep an application-level circular-invocation guard.
- Configure a bounded cache TTL and invalidate after publication or topology
  changes.
- Keep config/catalog fallback for continuity, but expose fallback use in
  telemetry and operational health.

## Cross-capability safety

- Discover, then authorize, then validate contracts, then apply FinOps/health
  constraints, then route and invoke.
- A cache hit or Registry match must never bypass Identity or Policies.
- Emit safe target evidence with journey and opaque identity references. Do not
  log queries, target ARNs, payloads, credentials, raw tokens, or raw principal
  identifiers.
- Registry outages must not break an explicitly configured fallback path;
  admission/profile failures must never be ignored.
- Use `registry_records_to_context_fragments` only after Registry governance
  decides the records are discoverable. Context may describe candidates;
  Routing remains the sole target-selection owner.

## Testing

- Validate create and update request shapes against the installed botocore GA
  service model without AWS.
- Unit-test every profile rejection and verify batch admission makes no writes
  when any manifest is invalid.
- Use injected clients for pagination, search, browse, batch retrieval, errors,
  and cache invalidation tests.
- Live-test one create → revise → submit/approve → discover → deprecate/delete
  lifecycle in the progressive validation operator.

## Certification evidence

- Run admission, lifecycle, architecture, and public-contract checks locally
  before a provider call.
- Use sanitized SDK fixtures for service shapes and error handling, but never
  label them provider-live.
- Keep the live topology to one disposable record lifecycle and bind evidence
  to the Registry ID, source fingerprint, record reference digest, and cleanup.
- Require separate Gateway/Routing/Identity evidence before claiming that a
  discovered target can be invoked.
