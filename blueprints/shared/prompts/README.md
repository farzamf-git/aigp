# Agentic Prompts

An ownership-first Prompt capability for treating prompts as immutable, versioned
artifacts rather than inline strings.

## What it does

- Defines immutable prompt artifacts, sections, hashes, and opaque references.
- Composes ordered sections and resolves explicit or host-selected versions.
- Supports local, in-memory, and version-aware S3 stores with safe fallback.
- Enforces deterministic token and instruction-quality policies.
- Defines publication, activation, rollback, caching, evaluation, and
  optimization seams without owning application workflow.
- Provides `PromptReferenceCatalog` for validating logical references,
  activation, artifact availability, and target compatibility at integration
  boundaries such as Registry publication.
- Emits content-free evidence with opaque identity and journey references.
- Assembles immutable prompt artifacts with structurally typed compiled Context
  views while preserving the static provider-cacheable prefix.
- Owns portable prompt configuration through
  `agentic_harness.shared.prompts.config.BasePromptGovernanceConfig`.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture, and shared-contract probes with the reusable
Testing capability. Prompts owns the consumer-side proofs for its Contracts and
Config dependencies. Certification uses structural fixtures and references;
it does not persist prompt text, invoke a model, access AWS, or select an
application's active prompt.

AIGP owns mechanism. A consuming application owns prompt text, active
versions, domain variables, infrastructure values, and release decisions.

## Package layout

```text
agentic_harness.shared.prompts/
├── artifacts/              # immutable models, sections, references, hashes
├── composition/            # compose, ordering, variables, Context runtime assembly
├── resolution/             # version precedence, fallback, bundle-aware resolver
├── governance/             # policies, analyzer, findings, enforcement
├── lifecycle/              # publication, activation, rollback ports and states
├── stores/                 # provider-neutral protocol, memory, filesystem
├── evidence/               # event names, telemetry, opaque identity context
├── integrations/
│   ├── aws/                # S3 provider adapter
│   ├── agentcore/          # config bundles and optimization candidate ports
│   ├── caching.py          # artifact-cache protocol and in-memory implementation
│   └── evaluation.py       # activation evaluation gate
├── testing/                # prompt-specific test doubles
├── references.py           # logical reference admission catalog
├── config.py               # canonical owner-local prompt configuration
└── __init__.py             # stable public SDK
```

The former flat modules remain compatibility facades:

```text
models.py      → artifacts/
hashing.py     → artifacts/hashing.py
composer.py    → composition/ + resolution/
governance.py  → governance/
store.py       → stores/ + integrations/aws/
telemetry.py   → evidence/
```

## Basic use

```python
from agentic_harness.shared.prompts import (
    LocalPromptStore,
    PromptPolicy,
    PromptResolver,
    PromptSection,
    compose,
)

artifact = compose(
    "data_extractor",
    [
        PromptSection.of("role", "You extract consumer application data."),
        PromptSection.of("output", "Return the bound structured output."),
    ],
    quality_policy=PromptPolicy(max_total_tokens=2_000),
)

resolver = PromptResolver(
    LocalPromptStore("src/example_application/app/prompts"),
    active_versions={"data_extractor": "v2"},
)
resolved = resolver.resolve("data_extractor")
```

Package-root imports remain the recommended application SDK. Ownership-specific
imports are available to AIGP implementers:

```python
from agentic_harness.shared.prompts.artifacts import PromptArtifact
from agentic_harness.shared.prompts.governance import PromptPolicy
from agentic_harness.shared.prompts.integrations.aws import S3PromptStore
from agentic_harness.shared.prompts.resolution import PromptResolver
```

## Owner-local configuration

The canonical portable configuration model is now owned here:

```python
from agentic_harness.shared.prompts.config import BasePromptGovernanceConfig

class ApplicationPromptConfig(BasePromptGovernanceConfig):
    """Application-selected defaults may be added without changing AIGP."""
```

The historical `agentic_harness.shared.config.features.BasePromptGovernanceConfig` export
remains a compatibility surface while applications migrate to this canonical
owner-local import. The Prompt capability imports only `ConfigModel` from
`agentic_harness.shared.config.base`.

## Integrations

AIGP is modular. Integrations depend on Prompt ports; generic Prompt
modules do not eagerly depend on providers.

| Integration | Prompt ownership | Other owner |
|---|---|---|
| Contracts | Opaque prompt refs and structural ports | Contracts owns shared schemas and safe references |
| Identity | Accepts purpose-separated `SafeReference` values | Identity creates and authorizes them |
| Observability | Emits payload-free lifecycle evidence | Observability exports and retains it |
| Caching | Defines immutable artifact-cache semantics | Caching may provide a durable implementation |
| Evaluation | Defines an activation gate | Evaluation scores candidates and returns a decision |
| AgentCore | Adapts injected config bundles and candidates | Host owns SDK context and deployment |
| AWS S3 | Reads immutable versioned objects | Deployment owns bucket, KMS, IAM, and publication |
| Guardrails | Exposes stable prompt and section references | Guardrails bind and enforce content policy |

## Consumer adoption impact

Consumer continues using the stable package-root API. Its eventual canonical
adoption should:

- subclass the owner-local prompt config;
- keep prompt Markdown and `ACTIVE_VERSIONS` in the application;
- inject its local/S3 stores and AWS client factory;
- inject AgentCore bundle access through `AgentCoreConfigBundleProvider`;
- supply identity/journey safe references and an Observability sink;
- use Evaluation to gate activation and Caching to cache immutable artifacts;
- retain domain variables and model-specific correctness tests in Consumer.

This refactor does not move Consumer code or prompt content and does not change
runtime behavior for existing imports.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
