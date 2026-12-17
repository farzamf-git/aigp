# Architecture

The Prompt capability separates domain ownership from provider integration while
keeping one small public SDK.

## Certification architecture

The declarative manifest under `certification/` fingerprints Prompts and names
local, architecture, and contract adapters. Prompts owns the consumer-side
proofs for Contracts and Config. The Testing capability executes those adapters
externally; registration does not resolve content, contact a store, invoke a
model, or select an active application version.

## Ownership map

```text
PromptConfig
    │
    ▼
resolution/precedence
    │ explicit version or host-owned active version
    ├─────────────── request-scoped bundle ───────────────┐
    ▼                                                     ▼
stores/PromptStore                                integrations/agentcore
    ├── stores/filesystem                         config bundle provider
    ├── stores/memory                                     │
    └── integrations/aws/s3                               │
    │ primary → optional fallback                         │
    └──────────────────────┬──────────────────────────────┘
                           ▼
                    PromptArtifact
                           │
           ┌───────────────┼────────────────┐
           ▼               ▼                ▼
     governance/       integrations/    evidence/
     deterministic     caching          lifecycle facts
     policy             immutable key    safe refs only
                           │
                           ▼
                    application/model use

PromptSection[] → composition/ordering → composition/composer → PromptArtifact
```

## Canonical modules

### `artifacts/`

Owns `PromptArtifact`, `PromptSection`, `PromptReference`, `ResolvedPrompt`, and
the SHA-256 content identity. It has no storage, SDK, telemetry, or application
behavior.

### `composition/`

Owns deterministic assembly. `DeclaredSectionOrder` preserves the historical
caller order. `PromptBudgetPolicy` and `PromptVariableRenderer` are structural
ports so composition does not own governance or a template engine.

### `resolution/`

Owns version precedence, primary/fallback reads, request-scoped bundle
selection, artifact construction, quality enforcement, and artifact-cache use.
The host still owns the active-version map.

Resolution precedence is:

```text
request-scoped bundle, when configured and available
    → explicit version
    → host-owned active version
    → primary store
    → fallback store on PromptStoreError
```

Explicit versions deliberately bypass request-scoped optimization bundles.

### `governance/`

Separates:

- policy thresholds (`policies.py`);
- deterministic analysis (`analyzer.py`);
- content-free results (`findings.py`);
- fail-closed exception behavior (`enforcement.py`).

No model call, network call, prompt snippet, normalized instruction body, or
provider tokenizer enters governance output.

### `lifecycle/`

Defines portable states and ports for publication, activation, and rollback.
It does not provide a release workflow, persistence implementation, approval
system, or evaluation algorithm. Those remain host/integration concerns.

### `stores/`

Owns the provider-neutral `PromptStore` protocol and local implementations.
S3 is under `integrations/aws` because it is a provider adapter, not the storage
contract itself.

### `evidence/`

Owns stable event names, the structural lifecycle hook, the Contracts evidence
adapter, and an opaque `PromptEvidenceContext`. Telemetry is fail-open and never
contains prompt content, backend locations, exception messages, tokens, or raw
principal identifiers.

### `integrations/`

Owns optional edges:

```text
AWS S3              → PromptStore
AgentCore bundles   → PromptBundleProvider
AgentCore optimizer → PromptOptimizationProvider
Caching             → PromptArtifactCache
Evaluation          → PromptEvaluationGate
```

Integrations point inward to Prompt-owned protocols. Generic modules never
initialize AWS or AgentCore SDK clients.

### `config.py`

Owns `BasePromptGovernanceConfig` and `PromptConfig`. The model derives from the
shared `agentic_harness.shared.config.base.ConfigModel` primitive but feature ownership stays
with Prompts.

## Existing runtime behavior

The historical behavior is preserved:

- package-root and flat-module imports still work;
- section order remains caller order;
- local and S3 sources use the same source strings;
- resolver cache remains process-local by default;
- fallback occurs only for `PromptStoreError`;
- rejected content is never cached;
- telemetry failures cannot affect composition or resolution.

## Cross-capability direction

```text
agentic_harness.shared.contracts       agentic_harness.shared.config.base
         ▲                     ▲
         └──────── agentic_harness.shared.prompts ────────┐
                                           │ ports/adapters only
       Identity ──safe refs───────────────▶ │
 Observability ◀─evidence hook──────────── │
      Caching ──artifact cache────────────▶│
   Evaluation ──activation gate───────────▶│
   Guardrails ◀─opaque prompt refs──────── │
```

Prompt does not import those sibling capabilities. Contracts and the Config
base primitive are its only AIGP dependencies.

## Consumer adoption

Consumer owns:

- domain prompt Markdown;
- active version selection;
- provider and infrastructure values;
- AWS client creation;
- domain variables and output contracts;
- release approval and evaluation policy.

Consumer consumes the package-root SDK today. A later application migration can
adopt the canonical config and AgentCore bundle adapter without changing the
artifact, resolver, policy, or store semantics introduced here.
