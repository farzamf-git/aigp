# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). Its deterministic
adapters do not import Temporal and require no credentials.

| Level | Proves |
| --- | --- |
| Contracts | Authority rechecks and reference-only journey continuation |
| Architecture | Lifecycle transitions, idempotency, fencing, replay compatibility, and fail-closed production profiles |
| Local | In-process checkpoint, retry, resume, and dead-letter behavior |
| Provider-live | A separately selected Temporal probe proves encrypted payloads, worker/client compatibility, replay, cancellation, and cleanup |

Local success does not claim Temporal availability. Provider-live is required
only when the Temporal backend is selected by a consumer.
