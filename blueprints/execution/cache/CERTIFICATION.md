# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). Deterministic
adapters use fakes or local backends and never require cache credentials.

| Level | Proves |
| --- | --- |
| Contracts | Private scopes, HMAC keys, authorization-before-cache, validation, and safe evidence adapters |
| Architecture | Backend ownership, production profile composition, async boundaries, TLS/IAM-ready Valkey configuration |
| Local | Exact, semantic, prompt-planning, tool-safety, expiry, invalidation, and single-flight behavior |
| Provider-live | Separately selected probes certify DynamoDB exact persistence, Valkey semantic write/read/revoke/cleanup, and provider-native prompt-cache evidence |

Local probes make no AWS or model calls. Provider-live runs only for configured
backends and must retain authorization checks before every cache effect.
