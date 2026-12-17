# Console best practices

- Require authorization code with PKCE for browser sign-in.
- Verify JWT issuer and audience at API Gateway and normalize only verified
  claims through Identity.
- Map provider tenants to opaque security domains server-side.
- Derive actions from deployment-owned role mappings, not caller headers.
- Configure the provider's verified access-token scope claim explicitly. For
  Cognito, project bounded custom user attributes into access-token claims with
  a tightly scoped Pre Token Generation V2 trigger; do not authorize the API
  with an ID token or assume a stored `custom:*` attribute is in the access
  token. Direct OIDC issuers may use a different deployment-owned claim name.
- Keep development identity headers out of the hosted OpenAPI contract; the
  hosted API consumes only API Gateway-verified JWT claims.
- Prefer the same-origin CloudFront API route. Enable CORS only for explicitly
  configured development or separately hosted origins.
- Require idempotency keys and optimistic versions on mutations.
- Keep raw prompts, tool payloads, tokens, and business evidence in owner
  systems; return bounded safe references.
- Use exact Control and system digests in CI and CD evidence.
- Execute long-running work through recoverable jobs.
- Make job events ordered and resumable through both bounded polling and
  `Last-Event-ID` SSE continuation.
- Label telemetry freshness and distinguish sampled traces from unsampled audit
  and authorization evidence.
- Make resilience overrides versioned, expiring, authorized, and reversible.
- Retain encrypted state through explicit lifecycle policy rather than accidental
  stack behavior.
- Build Lambda artifacts on Linux for the template's `arm64` architecture and
  import-test native dependencies in the matching Lambda runtime image before
  packaging. Host-built macOS or x86 wheels are not deployable evidence.
