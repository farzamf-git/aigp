# Design Principles

1. **Safety has explicit owners.** Detection, managed Bedrock mechanisms, and
   integration descriptors are separate packages.
2. **Local controls remain available.** Deterministic checks do not require AWS,
   a model, or network access.
3. **Managed controls fail closed when enabled.** Missing IDs/versions, mutable
   production versions, sensitive trace, and unsupported capability
   combinations are configuration errors.
4. **Authorization stays outside Guardrails.** Guardrails classifies and
   intervenes; Identity/IAM/Policies decide who may act.
5. **Gateway stays the network boundary.** Gateway invokes Guardrails adapters
   but does not absorb safety implementation.
6. **Evidence is content-free.** Enforcement happens first; observability cannot
   reverse it and never receives prompts, responses, matches, or credentials.
7. **Applications own business posture.** The reusable package supplies
   mechanisms. Consumer supplies lending-specific topics, PII actions,
   thresholds, escalation, and deployment composition.
8. **AWS capability constraints are executable.** GA availability, Region
   support, immutable versions, and incompatible features are validated locally
   and covered by SDK-shape tests.
9. **Regional singletons have exact ownership.** Account enforcement is never
   adopted, overwritten, or deleted by name or presence alone.
10. **Managed boundaries are not conflated.** Bedrock Runtime account
    enforcement and AgentCore Gateway Policy guardrails protect different
    transports and are configured independently.
11. **Promotion is discriminatory.** ACTIVE native safety policy requires a
    benign control, known-blocked input/output cases, and fresh exact-policy
    service evidence; connectivity alone is not certification.
