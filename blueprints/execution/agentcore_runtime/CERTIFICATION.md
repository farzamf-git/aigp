# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). Its adapters
return shell-free argument vectors and are test-only; production imports never
depend on `agentic_harness_testing`.

| Level | Proves |
| --- | --- |
| Contracts | Runtime invocation/context types, opaque identity evidence, and W3C journey propagation |
| Architecture | Ownership boundaries and fail-closed AgentCore specifications |
| Local | Host lifecycle, bounded invocation, stream closure, and injected host adapters with fakes |
| Provider-live | A separately selected AgentCore probe must deploy or attach to a Runtime, invoke it, verify correlated evidence, and clean up disposable resources |

Local certification uses no AWS credentials, model calls, or mutations.
Provider-live certification is environment-scoped and is not simulated by the
three deterministic probes.
