# Design principles

1. Invoke exactly one already-selected target.
2. Never hide routing or policy bypass as provider fallback.
3. Keep endpoint, API, model, region, and contract explicit and typed.
4. Require bounded output-token limits before provider dispatch.
5. Normalize only documented capability differences; never silently invent
   provider behavior.
6. Keep Gateway transport native and owned by the Gateway capability.
7. Keep provider-neutral contracts in Contracts, provider adapters in Inference,
   and application composition in the consumer.
8. Propagate only opaque, allow-listed identity and journey references.
9. Make direct Bedrock an explicit target, not an emergency production escape.
10. Keep imports lazy and a-la-carte adoption free of application dependencies.
