# Boundaries

## Certification boundary

Prompts owns its declarative manifest and consumer-side Contracts/Config
proofs. The Testing capability owns adapter execution and evidence; applications
own prompt content, active versions, and adoption probes. Registration never
reads prompt content or stores, and runtime Prompt modules must not import
`agentic_harness_testing`.

## Owned by the Prompt capability

- Immutable artifacts, sections, references, and content hashes.
- Deterministic section composition and ordering.
- Explicit/active version selection and primary/fallback resolution.
- Provider-neutral store, cache, bundle, evaluation, lifecycle, and
  optimization ports.
- Filesystem and in-memory stores.
- Version-aware S3 read adapter with injected/lazy client creation.
- Deterministic quality policies, analysis, findings, and enforcement.
- Payload-free lifecycle evidence and safe-reference context.
- Portable owner-local prompt configuration.
- Compatibility facades for the former flat package layout.

## Owned elsewhere

| Concern | Owner |
|---|---|
| Prompt text and domain variables | Consuming application |
| Active production version map | Consuming application/release authority |
| Structured input/output schemas | Contracts and consuming application |
| User/workload authentication and authorization | Identity |
| Trace/log export, retention, dashboards | Observability |
| Durable distributed cache implementation | Caching |
| Candidate scoring and release gate policy | Evaluation |
| Guardrail enforcement | Guardrails |
| S3 bucket, KMS, IAM, publication deployment | Deployment/application infrastructure |
| AgentCore SDK context and credentials | Host runtime |
| Model invocation and exact token accounting | Gateway/inference/FinOps |

## Integration rules

- Identity passes only purpose-separated `SafeReference` values.
- Observability is injected as a Contracts `TelemetrySink`.
- Caching implements `PromptArtifactCache`; authorization and version
  selection happen before any application uses cached content.
- Evaluation implements `PromptEvaluationGate`; a gate does not publish or
  activate by itself.
- AgentCore SDK calls are host-owned and injected into
  `AgentCoreConfigBundleProvider`.
- S3 clients are injected or lazily created; generic stores do not import AWS.
- Guardrails bind through opaque `PromptReference.ref` values.

## Compatibility

The following imports remain supported:

```python
from agentic_harness.shared.prompts import PromptResolver
from agentic_harness.shared.prompts.composer import PromptResolver
from agentic_harness.shared.prompts.models import PromptArtifact
from agentic_harness.shared.prompts.store import S3PromptStore
```

Canonical ownership imports are:

```python
from agentic_harness.shared.prompts.artifacts import PromptArtifact
from agentic_harness.shared.prompts.integrations.aws import S3PromptStore
from agentic_harness.shared.prompts.resolution import PromptResolver
```

`agentic_harness.shared.config.features.BasePromptGovernanceConfig` remains available as a
compatibility surface. New consumers should use
`agentic_harness.shared.prompts.config.BasePromptGovernanceConfig`.

## Non-goals

- No Consumer or other application logic.
- No prompt content or embedded active versions.
- No general dependency-injection framework.
- No built-in template language.
- No automatic activation of optimized prompts.
- No direct imports of Identity, Observability, Caching, Evaluation, Gateway,
  Guardrails, Runtime, application, deployment, or script packages.
