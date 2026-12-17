# AIGP Evaluation

An offline-first, framework-neutral quality capability for agent systems. It gives
applications stable contracts and reusable execution machinery while leaving
business datasets, thresholds, privacy projections, and judge prompts with the
adopting application.

> **Target (plan CTL-3, BLD-2, OBS-2):** Control owns the required evaluation set, Build's CI runs it, and online evaluations feed the Execute persona's observability views. Evaluations are off by default in demo and on in prod. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Runs deterministic and model-backed checks over versioned datasets and
  normalized trajectories.
- Gates output quality, identity controls, routing, tools, latency, token use,
  and architecture efficiency with absolute and baseline-relative budgets.
- Normalizes local, AgentCore, and Bedrock results into one immutable
  `EvaluationRun`.
- Certifies exact managed subjects, including a GA AgentCore Harness version
  behind a READY named endpoint, without owning that Harness lifecycle.
- Runs availability-only provider failover: a bad quality result remains
  authoritative and never triggers a more favorable provider.
- Provides time- and session-bounded shadow/canary campaigns without claiming
  that a reference dataset was executed. Campaign launch returns a serializable
  checkpoint so collection and teardown can resume in another CI/CD process.
- Tracks exact Evaluation-owned AgentCore and Bedrock jobs so Deployment can
  stop, delete, and clean their bounded output safely.
- Emits privacy-safe evidence and exposes typed integration ports for Identity,
  Observability, Health, FinOps, CI/CD, Inference, and Routing.

## Ownership structure

```text
agentic_harness.governance.evaluation/
├── contracts/       immutable models and dependency-inversion protocols
├── datasets/        portable bundles, registries, and dataset adapters
├── trajectories/    normalized evidence sources
├── evaluators/      correctness, operations, identity, routing, architecture, judgment
├── execution/       runner, budgets, suites, reports, managed-job lifecycle
├── providers/
│   ├── local/       in-memory deterministic execution
│   ├── agentcore/   injected clients, batch-job request and normalization
│   └── bedrock/     injected clients, model-evaluation request and normalization
├── campaigns/       non-production AgentCore shadow/canary lifecycle
├── optimization/    recommendations, digest-bound approval, A/B analysis
├── lifecycle/       manifest-bound cleanup of Evaluation-owned AWS resources
├── evidence/        content-free lifecycle events
├── integrations/    typed optional ports to compatible capabilities
├── profiles/        local and production composition policy
└── top-level modules retain thin compatibility exports
```

The concern modules under `evaluators/` are the public ownership surfaces.
`deterministic.py` remains their shared pure implementation kernel so comparison
and result-building rules are not duplicated.

## Minimal local use

```python
from agentic_harness.governance.evaluation import (
    DatasetManifest,
    EvaluationCase,
    EvaluationRunner,
    ExactMatchEvaluator,
    InMemoryDataset,
    InMemoryTrajectories,
    RegressionBudget,
    TrajectoryEvidence,
)

dataset = InMemoryDataset(
    DatasetManifest(name="routing", version="v1", case_ids=("approve",)),
    [EvaluationCase(case_id="approve", input={}, expected="approved")],
)
trajectories = InMemoryTrajectories(
    [TrajectoryEvidence(case_id="approve", output="approved")]
)
run = EvaluationRunner([ExactMatchEvaluator()]).run(
    dataset,
    trajectories,
    budget=RegressionBudget(max_failure_rate=0, min_mean_score=1),
)
```

## Application extension

Applications extend, rather than fork, the evaluator registry:

```python
from agentic_harness.governance.evaluation.datasets import (
    deterministic_evaluator_registry,
    load_bundle,
    run_bundle,
)

registry = deterministic_evaluator_registry()
registry["domain_judge"] = lambda options: build_domain_judge(**options)
run = run_bundle(load_bundle("quality.json"), registry=registry)
```

An application should keep:

- its dataset files and suite membership;
- business thresholds and expected outcomes;
- privacy-safe projections from domain records;
- judge prompts and model choice;
- concrete Identity, Observability, Health, FinOps, CI/CD, Inference, and AWS
  client adapters.

It should reuse:

- bundle validation and evaluator allowlisting;
- runner, suite, budget, report, and result contracts;
- provider job mechanics, bounded asynchronous lifecycle, and
  availability-only failover;
- exact managed-subject verification and privacy-safe evidence correlation;
- online campaign lifecycle;
- recommendation and A/B-test governance.

For AgentCore Harness subjects, the application supplies the exact Harness ARN,
immutable version, endpoint ARN, endpoint name, trace service name, and explicit
session IDs. Evaluation verifies `GetHarness` and `GetHarnessEndpoint` before
and after the AgentCore batch, requires the trace service to match the endpoint,
filters to sessions carrying the run-scoped opaque subject-binding prefix, and
requires both `liveVersion` and `targetVersion` to equal the certified version.
Before launch, Consumer proves that the exact session is indexed by CloudWatch
Transaction Search. Unified telemetry is queried in the Runtime's own
`/aws/bedrock-agentcore/runtimes/...` log group; split telemetry is queried in
the shared `aws/spans` group and also requires the matching Runtime-log event.
Polling is bounded and tolerates delayed ingestion.
Runtime/Deployment still owns Harness and endpoint provisioning and cleanup.

Managed provider encryption is one application-supplied Evaluation CMK. The
same key is projected to Bedrock `customerEncryptionKeyId` and AgentCore
`kmsKeyArn`; the reusable package only carries the typed request fields and
never discovers keys or creates credentials. Configuration-bundle operations
use the adopting caller's credentials through forward access sessions, not a
broad AgentCore service-principal key grant. Consumer scopes data-key, decrypt,
and re-encryption access to the regional AgentCore endpoint and the
`configurationBundleArn` encryption context. `kms:DescribeKey` is granted
separately for key validation because it does not carry that encryption
context. The same least-privilege rule applies to the other AgentCore caller
paths: evaluator, batch-evaluation, and recommendation crypto operations are
split into separate IAM statements scoped by `evaluatorArn`,
`batchEvaluationArn`, and `recommendationArn` encryption contexts. Bedrock and
S3 key use is separate from AgentCore FAS access. Preview dataset caller access
is an explicit opt-in exception because presigned dataset reads do not carry
source or encryption context.

Campaign checkpoints retain the exact config ARN/ID, mode, dataset identity,
launch time, session IDs, ownership tags, and CMK reference. The reusable
package exposes the serializable handle and persistence port; the adopting
application must bind that port to a durable encrypted store. Consumer uses a
versioned Evaluation-CMK-encrypted S3 prefix and restores by campaign ID across
separate CodeBuild launch, collect, and teardown executions. The collection
batch reuses the same ownership tags and configured CMK. Each completed batch
ID/ARN is added to the checkpoint before the process returns, so teardown in a
later process removes the collection jobs as well as the online configuration.
If checkpoint persistence fails, Consumer compensates the just-created online
configuration or batch and fails closed instead of returning an untracked
campaign. The Consumer checkpoint adapter uses conditional S3 writes keyed by
the current entity tag. Teardown first obtains an exclusive token-bound claim
with a bounded lease (300 seconds by default). Another worker is rejected while
the lease is active; after expiry it may take over with a compare-and-swap
write. Only the claimant token can finalize the conditional encrypted
tombstone. The lease is not renewed, so an overlong teardown is safely resumed
after expiry.

Managed-resource ownership follows the same boundary. The reusable lifecycle
decorators record the exact ID, ARN, kind, tags, and bounded output reference
immediately after a successful create/start response. Consumer persists each
record to an environment-partitioned, Evaluation-CMK-encrypted S3 ledger.
Teardown consumes that ledger as its authoritative inventory and reconciles the
current GA taggable AgentCore Evaluation resource classes plus tagged Bedrock
jobs. Creation requests carry deterministic idempotency tokens. If the durable
ledger write fails after AWS accepts creation, the adapter attempts immediate
compensating deletion and surfaces an exact reconciliation requirement if AWS
has not yet reached a deletable state. Bedrock compensation is injected by the
adopting application and uses the same lifecycle as normal teardown, so the job
and its versioned output are removed together. Bedrock output deletion is
additionally confined to the application-approved bucket and slash-bounded
output root.
Mutable tags are never the primary ownership boundary. Preview datasets remain
ledger-only.

AgentCore batch deletion does not remove its CloudWatch per-session results.
Consumer therefore provisions an application-owned, CMK-encrypted custom
result log group outside the reserved
`/aws/bedrock-agentcore/evaluations/` namespace, passes its exact name as a
dedicated destination, and applies bounded retention only to that group after
deleting the managed batch record. Batch evaluation writes with the caller's
credentials, so Consumer grants the runner role exact log-stream permissions;
it does not add a service-principal delivery resource policy. Portable adopters
that do not configure an owned group use `SOURCE_LOG_GROUP`, and Evaluation
never changes retention on that shared trace group.

Consumer demonstrates this pattern in `src/example_application/app/evaluation`: the offline module only
registers consumer judge factories, the suite owns consumer dataset policy, the
trajectory module owns consumer privacy projection, online campaigns and
optimization inject Consumer identity/telemetry/FinOps policy plus owned
resource tags and the Evaluation CMK, and AWS composition injects
ownership-recording clients into the
reusable provider adapters. `build_consumer_agentcore_optimization` is the
canonical Consumer composition for recommendation and A/B-test creation.

AgentCore batch evaluation, online evaluation, evaluators, recommendations,
configuration bundles, and A/B testing are treated as the managed production
surfaces. AgentCore dataset management and dataset runners remain isolated
behind preview-only profiles until AWS declares them generally available.
Consumer deploys with `EnablePreviewEvaluationDatasets=false`; that default
removes dataset API IAM and dataset-specific KMS grants. Explicit opt-in adds
only the documented dataset lifecycle and tag operations.

Evaluation CMKs, roles, persistence/output references, result-group
configuration, and cross-Region inference acceptance are deployment, CI/CD,
campaign, and teardown inputs. They are deliberately absent from ordinary
agent-runtime environments. Consumer runtimes emit telemetry for Evaluation but
cannot administer Evaluation resources.

## Compatibility

Existing public imports such as `agentic_harness.governance.evaluation.models`,
`agentic_harness.governance.evaluation.runner` and package-root
exports remain available. New code should import from the ownership package
that owns the concern.

The canonical asynchronous lifecycle API is
`agentic_harness.governance.evaluation.run_job_to_completion`. Delivery
consumes the resulting evaluation evidence but does not re-export this
Evaluation-owned lifecycle API.

## Dependencies

The capability depends on Pydantic, `agentic_harness.shared.contracts`, and
`agentic_harness.shared.config`. It
does not import boto3, application code, identity implementations,
observability implementations, or pipeline implementations. Managed clients and
cross-capability integrations are injected at the composition root.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).

## Certification

The manifest registers deterministic evaluator behavior, package boundaries,
public contracts, and the cross-capability ports Evaluation actively calls:
Config, Contracts, Identity, Observability, Health, FinOps, Inference, and
Routing. CI and CD consume Evaluation artifacts, so their packages own those
edge probes.
