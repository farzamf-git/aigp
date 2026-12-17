# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). Deterministic
adapters use local stores and injected clients; no memory content is persisted
outside the test process.

| Level | Proves |
| --- | --- |
| Contracts | Namespace isolation, authorization-before-effect, and content-free evidence |
| Architecture | Provider boundaries, lazy AWS clients, and AgentCore resource serializers |
| Local | Retrieval modes, revision publication, idempotency, and lifecycle transitions |
| Provider-live | A separately selected AgentCore Memory probe proves tenant-isolated write/retrieve/delete and correlated evidence against a disposable resource |

Local certification validates installed SDK shapes with fakes but makes no AWS
calls. Provider-live is required to certify the selected AgentCore backend.
