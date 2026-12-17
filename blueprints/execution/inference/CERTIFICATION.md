# Certification

The capability manifest is
[`certification/manifest.json`](./certification/manifest.json). Registration
adapters are test assets and do not enter the inference runtime dependency
graph.

| Level | Proves |
| --- | --- |
| Contracts | Normalized invocation/evidence and content-free telemetry seams |
| Architecture | One selected target is invoked; Gateway cannot silently fall back to Bedrock |
| Local | Model/API normalization and provider-compatible request handling with fakes |
| Provider-live | A separately selected probe invokes the configured Bedrock or Gateway target, verifies usage/evidence, and stays within its model-call budget |

Local probes make no model or network calls. Provider-live proves the selected
provider path and is not implied by fake-client success.
