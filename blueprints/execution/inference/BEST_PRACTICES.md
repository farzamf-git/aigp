# Best practices

- Use explicit regional clients and application inference profiles.
- Set a positive output-token limit for every invocation.
- Prefer Converse for provider-neutral Bedrock Runtime use; select compatible
  APIs explicitly when their features are required.
- Put production model traffic behind the authenticated AgentCore Gateway when
  centralized policy, quotas, and target governance are required.
- Never fall back around Gateway after an authentication, authorization, policy,
  quota, or transport failure.
- Bind each route target to a Registry record, contract, prompt, guardrail,
  budget profile, and observable target reference.
- Authorize before cache lookup; scope cache entries by identity and target.
- Record target/API/endpoint, latency, usage, cache status, and bounded outcome;
  never record prompts, responses, tokens, credentials, or raw principal IDs.
- Apply Bedrock Guardrails directly on native Converse and configure the
  equivalent managed control on translated Gateway targets.
- Use standard SDK retries by default; use adaptive retries only with an
  isolated client per throttling dimension.
- Test capability rejection, exact-target dispatch, Gateway fail-closed
  behavior, direct test-only behavior, usage normalization, and guardrail
  intervention independently.
