# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). The adapters
exercise only reusable orchestration definitions and engines; they contain no
Consumer plans or handlers.

| Level | Proves |
| --- | --- |
| Contracts | Typed graph-v2, coordination, execution-limit, verification, durable-binding, and payload-free evidence contracts |
| Architecture | Acyclic topology, deterministic joins, bounded expansion, checker independence, strict production metadata, and externally owned controls |
| Local | Deterministic engines, graph digest/diff/rendering, limit enforcement, adapter evidence reconciliation, and all 14 MAST fixtures |
| Provider-live | Consumer suites prove the selected framework adapter, AgentCore policy-session continuity/denial, durable replay, and configured external controls |

Local certification is framework- and provider-free. Strands or another
scheduler is provider-live/adoption evidence, not a prerequisite for the core
local probe.

Recommended certification order:

1. provider-free contracts and graph validation;
2. local engine and execution-limit tests;
3. shared adapter conformance through `aigp-agentic-harness-testing`;
4. native Strands graph/workflow/swarm adapter tests;
5. Temporal test-server replay and Worker Versioning tests;
6. one minimal AgentCore canary proving propagated identity, one logical policy
   session, an allowed sequence, and a deliberate denied action.

References:

- [MAST paper, NeurIPS 2025](https://proceedings.neurips.cc/paper_files/paper/2025/hash/b1041e52d3be19f0a9bc491657488e4a-Abstract-Datasets_and_Benchmarks_Track.html)
- [AgentCore temporal policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal-policy.html)
- [Temporal durable execution](https://docs.temporal.io/encyclopedia/durable-execution)
