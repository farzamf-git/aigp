# Governed catalogue and optional AIGP Development Kit

> **Target (plan BLD-1, CTL-4, X-7).** In the target design Build does not
> write code: the Builder uploads code and proves compliance, and the
> generator's templates stay as guides only. The Platform Controller approves
> tools, MCP servers (shared at the hub or per spoke) and retrieval tools into
> the hub or spoke catalog; the Executor deploys, and in production is never the
> preparer of the plan they approve (in demo `separation_of_duties` is off and
> the approval records "off (demo)"). See the
> [platform planes page](../../docs/platform-planes.html) and the
> [implementation plan](../../docs/ROADMAP.md). The rest of
> this page describes today's code.

The catalogue extends Registry metadata. Delivery owns the bounded generator;
Build, Testing/Evaluation and Execute keep their existing authority. An
application may consume AIGP directly or use ordinary manifest onboarding
without the development kit.

The Runtime package has no dependency on this generator, the Console or a
framework. The new public metadata types are in
`agentic_harness.control_plane.registry.marketplace`; optional tooling is in
`agentic_harness_delivery.development`.

## Application journey

1. Allocate an application/environment through the existing onboarding flow.
   Its approved platform registration profile supplies shared service bindings.
   Catalogue rows, counts, artifacts, project history and helpers are queried
   only inside that exact composite scope.
2. Apply the existing Build setup and Control profile. Runtime, SDK,
   orchestration, workload identity, budget and CI/evaluation choices retain
   their registered owner schemas. Generation resolves one inherited Gateway
   and Registry from the approved platform service registration. It never
   creates per-template copies. Existing configured resource bindings provide
   the legacy adopter path.
3. Select an approved immutable asset version. Inspect source revision,
   signature/attestation, artifact digest, license/support, compatibility,
   required dependencies, permissions, egress and gates. Deprecation warns;
   revocation blocks new generation, nomination and promotion.
4. Preview the optional adapter and its supported feature matrix. Generate an
   application-owned bundle. Source is editable; inherited controls,
   dependency pins, contract references, CI gates and onboarding/deployment
   input metadata require regeneration through their owners.
5. Apply source edits, then bind the exact application source revision and
   artifact digest. This is a declaration awaiting independent CI validation,
   not evidence that the source exists or passed checks.
6. Run ordinary Build CI/evaluations. The trusted worker must inspect actual
   checked-out source and verify every generated/edited file digest, the
   complete asset lock and current controls. Its signed candidate must bind
   the submitted marketplace lineage snapshot and matching source evidence.
   The reference composition worker (target: the `onboarding-agent` use case,
   demo and prod variants, v27) deliberately refuses to certify generated
   applications because it does not implement that application source gate.
7. Nominate the certified candidate in Build. Execute prepares/reviews the
   exact deployment, promotes and executes through existing Execute
   mechanisms. Provider acceptance, admission, runtime health and cost remain
   separately observed facts.

## Publication and review

`AssetManifest` is an immutable content/provenance/compatibility envelope.
`CatalogueVersion` holds owner-local revisioned lifecycle metadata, separate
from the content digest. Draft → submitted → approved is the normal path.
Quarantine returns to publisher submission. Approval may be refreshed using
fresh verification; deprecation may be lifted by review. Revocation is
terminal for that version.

The current authenticated principal must be the publisher. A different
principal with the exact scoped review grant must review it. A trusted
deployment-configured verifier checks signature, provenance subjects,
dependency/vulnerability analysis, license and tests. Configure its factory
with `AIGP_CONSOLE_MARKETPLACE_VERIFIER_FACTORY=module:function`; the browser
cannot supply a factory or verifier. The factory returns an object implementing
`AssetVerifier.verify` and an `AssetVerification` bound to scope, manifest
digest, artifact digest, signature, attestation, checks, evidence and expiry.
No default “always approved” verifier ships.

Approval fails closed if the verifier, proof, exact dependency or current
configuration is unavailable. The two bundled generic publisher inputs
(`request-service` and `review-workflow`) are drafts; their placeholder
signature/source references are not cryptographic verification and must be
replaced by real publisher artifacts before production approval.

| Scoped grant | Capability |
| --- | --- |
| `marketplace:read` | Metadata, compatibility, project summaries and upgrade previews |
| `marketplace:download` | Exact template bytes and project source/configuration |
| `marketplace:publish` | Own immutable version publication and submission |
| `marketplace:review` | Independent quarantine/approval/verification refresh/deprecation/revocation |
| `marketplace:generate` + `build:edit` + artifact read | Bounded generation under current inherited controls |
| `marketplace:generate` + `build:edit` + `build:submit-ci` + artifact read | Bind source for ordinary certification |

The Console personas (Owner (platform), Control, Build, Execute, Super user)
remain presentation defaults. Explicit action/scope grants and the current policy authorizer are the
server authority; catalogue access alone grants no invocation or deployment.
Lifecycle commands use the same finite/unique-field JSON parser, durable
idempotency and revision compare-and-swap conventions as onboarding.

## Deterministic generation and artifacts

The renderer is `renderer:aigp-static-json@1`. It consumes typed
`GenerationSpec` and exact `LockedAsset` values. All required dependencies must
be present at exact manifest/artifact digests. Optional dependencies remain
declared integrations; they are not installed implicitly.

Publisher files are literal. Parameters are serialized into non-secret JSON,
never expanded into code. Rendering performs no subprocess, network call,
dynamic template/plugin import or provider operation. Relative paths reject
traversal, hidden directories, symlinks at the CLI destination, Windows device
names, case aliases and file/directory overlap. Files and total bytes are
bounded. A separate approved isolated CI runner is required to execute
application-owned code.

The bundle includes a thin public-Runtime composition root, selected optional
adapter, exact requirements, application/interface contract references,
dependency lock, current Control/bindings, CI/evaluation inputs and ordinary
onboarding/deployment input references. `onboarding-inputs.json` supplies
inputs to the existing draft API; it is deliberately not a new registration
protocol or an admission grant.

The CLI uses this same generator:

```console
python -m agentic_harness_delivery.development \
  --request generation-request.json --assets approved-assets.json \
  --output /absolute/new/application-directory
```

Omit `--output` for JSON preview. It never overwrites an existing project or
deploys/registers/promotes anything. Exact package pins install independently
of the generator service and sibling repositories. Generated applications
import the installed public Runtime package, not Delivery or the marketplace.

Template downloads return digest-bound canonical artifact content, verified
again in the browser. Generated bundles record normalized input digest,
renderer, asset closure, publisher/source/signature references, each generated
file digest, each applied edited-file digest and the actual source revision/
digest declared for CI. API replay returns the original detached response,
even after later revisions.

Source binding writes a durable Console lookup fence before the scoped
selection transaction. A partial storage failure therefore closes the legacy
CI path and can be reconciled by retrying the same command. Active
certification blocks edits; a changed setup, Control, shared service binding
or asset approval prevents later certification/promotion.

## Supported optional adapters

Pinned framework versions were read from primary PyPI metadata on
2026-10-23 and installed for conformance checks.

| Adapter | Pin | Supported seam | Explicitly unsupported |
| --- | --- | --- | --- |
| `adapter:aigp-callable@1` | Installed coordinated AIGP release | Synchronous typed request/result over an application-supplied governed callable | Direct model/tool clients, streaming, checkpointing, cancellation, durable replay |
| `adapter:strands-tools@1` | `strands-agents==1.62.0` | Actual `@tool` facade over the same governed callable | Full Strands model/agent loop, direct providers/tools and unsupported features above |
| `adapter:langgraph-node@1` | `langgraph==1.2.16` | Actual `StateGraph` node/edges/compile/invoke over the same callable | Checkpointer/interrupt/resume integration, direct providers/tools and unsupported features above |

The application supplies the admitted inbound user/workload/delegation,
current policy, model/tool routes, budget reserve/settle/release, safe telemetry,
required evaluation and human-review boundary. Framework instrumentation or a
trace ID does not implement those controls.

Controlled conformance proves both installed framework seams preserve
contracts and denial behavior and cross that boundary. It also checks that a
controlled idempotent boundary avoids duplicate budget settlement on retries.
It does not certify real IdP/delegation, Gateway enforcement, billing or a
provider telemetry path. Streaming/cancellation/replay cannot be selected as
supported features on these descriptors.

```console
uv run --no-sync --with strands-agents==1.62.0 --with langgraph==1.2.16 \
  python -m pytest tests/unit/test_development_frameworks.py
```

## Upgrades, revocation and evidence

Upgrade previews identify changed compatibility/dependencies/parameters,
permissions, gates and egress. They assert no cost or state/codec migration
estimate when none is available. Explicit regeneration records the previous
generation reference for upgrade/rollback history; no deployed version is
silently changed. Exact template → project → applied edits → signed candidate
→ executed release lineage remains visible with release projections.

Revocation identifies retained project/candidate lineage and blocks future
adoption/promotion. It does not kill a running workload. Policy/lifecycle owners
decide incident response, drain/rollback and retention separately.

The catalogue depends on the existing scoped durable repository and immutable
artifact store. Packaged applications do not query this service on invocation.
Current policy and revocation checks still apply when initiating a new
certification/promotion.

## Primary design references

- [Backstage template authorization](https://backstage.io/docs/features/software-templates/authorizing-scaffolder-template-details/)
  informed separate template/action/task ownership permissions.
- [OCI artifact manifests](https://github.com/opencontainers/image-spec/blob/main/manifest.md)
  informed digest-addressed content; OCI transport is optional.
- [SLSA build provenance](https://slsa.dev/spec/v1.2/build-provenance)
  informed subject/input/source verification. This implementation makes no
  SLSA-level certification claim.
- [Strands Python tools](https://strandsagents.com/docs/user-guide/concepts/tools/python-tools/)
  and [LangGraph graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
  informed the pinned adapters actually exercised above.
