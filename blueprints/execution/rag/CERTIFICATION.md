# Certification

The canonical capability manifest is
[`certification/manifest.json`](certification/manifest.json). Adapter commands
are shell-free argument vectors and remain outside the runtime package.

| Level | Proves |
| --- | --- |
| Contracts | Public models, provider neutrality, protected-field separation, and content/evidence boundaries |
| Architecture | Authorization ordering, capability admission, tenancy, lifecycle, and cross-capability ownership |
| Local | Deterministic tool execution, normalization, citations, abstention, denial, and revision transitions without AWS |
| Provider-live | An explicitly configured existing provider performs bounded retrieval and emits privacy-safe evidence |

Local certification uses no AWS credentials, model calls, or mutations.
Provider-live certification is explicit, read-only with respect to provider
configuration, and is never simulated by the local probes.

Provider-live evidence must prove:

- the active provider and Region;
- a successful authorized retrieval with source citations;
- a denied or zero-leakage unauthorized canary;
- prompt-injection or stale-source abstention;
- current authority before cache/provider access;
- content-free trace, policy, cost, health, and audit correlation;
- cleanup of any run-owned disposable fixture revision.

Adopter-owned native AgentCore Gateway certification additionally verifies
connector
discovery, the pinned `bedrock-knowledge-bases` semantic version, the
`Retrieve` configuration, fixed Knowledge Base binding, exact KB/KMS IAM, and
successful content-free invocation evidence with and without an
application-supplied verified `userContext`.

The first release does not certify provider-native generation, streaming, or
agentic retrieval.
