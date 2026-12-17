# AIGP Evaluation Architecture

## Ownership flow

```text
Application-owned policy
  dataset files | thresholds | privacy projection | judge prompt
                |
                v
datasets/ ---> contracts/ <--- trajectories/
    |               |              |
    +---------------+--------------+
                    v
               execution/
             runner + suites
                    |
        +-----------+-----------+
        |                       |
 evaluators/                providers/
 deterministic/judge       local/AgentCore/Bedrock
        |                       |
        +-----------+-----------+
                    v
           EvaluationRun + gate
                    |
          evidence/ + integrations/
                    |
        Observability | Health | FinOps | CI/CD
```

## Package responsibilities

1. `contracts/` owns immutable portable values and protocols. No provider or
   application type may leak into these contracts.
2. `datasets/` owns strict JSON bundles, evaluator specifications, allowlisted
   evaluator registries, and dataset adapters.
3. `trajectories/` owns normalized evidence sources. The host performs
   collection and redaction before constructing `TrajectoryEvidence`.
4. `evaluators/` exposes concern-oriented modules for correctness, operational
   budgets, identity controls, routing, architecture efficiency, and judgment.
5. `execution/` owns the evaluation matrix, exception isolation, aggregation,
   regression budgets, suite gates, portable reports, the asynchronous job
   protocol, and its provider-neutral managed-job lifecycle implementation.
6. `providers/` owns provider request mechanics and result normalization over
   injected clients. It does not create credentials or clients.
7. `campaigns/` owns reusable shadow/canary lifecycle and refuses datasets that
   are not explicitly non-production.
8. `optimization/` owns immutable recommendations, digest-bound approval,
   experiment creation, and winner analysis. Promotion remains external.
9. `evidence/` emits bounded events that contain no prompts, outputs, case IDs,
   principal IDs, or trace payloads.
10. `integrations/` defines optional ports; compatible capabilities implement them.
11. `profiles/` packages composition policy without constructing infrastructure.
12. `lifecycle/` owns exact inventory and dependency-ordered deletion only for
    evaluators, online configs, batches, recommendations, A/B tests,
    configuration bundles, preview datasets, and Bedrock evaluation jobs plus
    their exact versioned output prefixes.

## Offline execution

```text
run_bundle(bundle, registry)
├─ validate strict bundle
├─ build evaluators from allowlisted registry
├─ create InMemoryDataset + InMemoryTrajectories
└─ EvaluationRunner.run(...)
   ├─ resolve each trajectory exactly once
   ├─ run every evaluator; exceptions become failed results
   ├─ summarize score, latency, and tokens
   ├─ apply absolute/baseline regression budget
   ├─ publish immutable run to sinks
   └─ raise only after publication when enforcement is enabled
```

## Managed provider execution

```text
Consumer composition root
├─ constructs hardened boto3 clients
├─ constructs AgentCore/Bedrock pass-through adapter
├─ wraps create/start operations with ownership recording
├─ persists exact references in the host-owned encrypted ledger
├─ maps Consumer settings -> reusable provider spec
├─ selects Evaluation's managed-job runner
└─ calls provider job
   ├─ verifies the exact managed subject when configured
   ├─ Evaluation constructs validated request
   ├─ injected runner launches and polls
   ├─ host fetches provider-owned output when required
   └─ Evaluation normalizes to EvaluationRun
```

AgentCore, then Bedrock, then local is a composition policy rather than a hard
dependency. `run_provider_chain` fails over only if a provider cannot produce a
run. A run that fails its quality budget is a valid, authoritative result.
Successful governed AgentCore-to-Bedrock fallback is accepted as degraded
managed evidence only when the exact two-attempt chain, alert reference, and
manual-approval requirement are present. Bedrock model evaluation cannot
certify an AgentCore Harness subject or be labelled as exact Harness
certification.

## AgentCore Harness subject boundary

```text
Runtime/Deployment owner
  creates Harness -> immutable V7 -> named endpoint "production"
                                      |
                                      v
Evaluation owner                 read-only verification
  exact Harness ARN + V7 + endpoint ARN/name
  GetHarness(V7) == READY
  GetHarnessEndpoint(production) == READY
  liveVersion == targetVersion == V7
                                      |
                                      v
  Consumer composition invokes one bounded, tool-free synthetic session
  and waits for the exact Transaction Search span:
    unified -> Runtime's own /aws/bedrock-agentcore/runtimes/... log group
    split   -> shared aws/spans plus the exact Runtime-log event
                                      |
                                      v
  AgentCore batch over explicit CloudWatch session IDs
  serviceName == HarnessName.endpointName
  repeat exact Harness/endpoint verification after completion
  -> opaque subject reference + version + binding_verified
```

The reusable Evaluation package does not create, update, invoke, promote, roll
back, or delete the Harness or endpoint. Consumer's release-certification
composition invokes one bounded synthetic session solely to create
subject-bound telemetry; Runtime/Deployment still owns Harness and endpoint
provisioning, promotion, rollback, and deletion.

## Campaigns and optimization

Campaigns may only use datasets marked `synthetic`, `shadow`, `canary`, or
`non_production=true`. Collection is bound to the launch timestamp, exact end
timestamp, and optional run session IDs. The dataset is a versioned reference
for policy and comparison; online traces are the executed source, and evidence
explicitly records `dataset_executed=false`. Collection never mutates the
dataset or promotes live payloads. Launch returns an immutable, JSON-serializable
`CampaignHandle`; a later process reconstructs it to preserve the exact config,
dataset, time window, sessions, ownership tags, and CMK. Collection applies
those tags and that CMK to the AgentCore batch. Consumer binds the checkpoint
port to a versioned, Evaluation-CMK-encrypted S3 prefix and provides a dedicated
CodeBuild project whose launch, collect, and teardown builds can run in separate
processes. The checkpoint also carries every collection batch ID/ARN. A failed
checkpoint write compensates only the resource created by that operation and
does not advance in-memory state. Updates use S3 entity-tag preconditions.
Teardown acquires a token-bound, expiring compare-and-swap claim before AWS
mutation. The default lease is 300 seconds, active claims are exclusive,
expired claims may be taken over, and only the exact claimant token can write
the conditional encrypted tombstone. There is no lease renewal; an overlong
teardown is resumed by a new claimant after expiry.
Managed batch deletion is followed by bounded retention only when the resolved
destination exactly matches the application-owned custom Evaluation result log
group. AgentCore writes batch output with the caller's credentials. Consumer
therefore grants the runner exact log-stream access and does not grant the
AgentCore service principal a CloudWatch delivery resource policy. A portable
composition without a custom owned group uses the source group, which remains
outside the Evaluation ownership boundary.

## Managed-resource ownership

```text
validated create/start request with exact owner tags
       + deterministic idempotency token
                    |
                    v
          AgentCore or Bedrock API
                    |
          documented ID + ARN response
                    |
                    v
 reusable ownership-recording decorator
                    |
                    v
host persistence port (Consumer: versioned S3 + Evaluation CMK)
          | success                         | failure
          |                                 v
          |                    injected lifecycle compensates
          |                    exact job + bounded output
          |                                 |
          |                   delete or explicit reconciliation failure
                    |
                    +---- exact GA tag reconciliation for orphan recovery
                    |
                    v
exact account/Region/environment teardown plan
       + approved Bedrock S3 output root
                    |
                    v
 Deployment approved inventory -> dependency-ordered cleaner
```

The reusable package owns the recording contract and provider response mapping.
Consumer owns credentials, S3/KMS configuration, environment partitioning, and
the concrete store. The ledger is authoritative; current GA tag reconciliation
only recovers resources whose create succeeded before their ledger write did.
Preview datasets remain ledger-only. This prevents prefix-based
cross-environment deletion.

Consumer defaults `EnablePreviewEvaluationDatasets` to `false`, omitting every
dataset API permission and dataset-specific KMS statement. Explicit application
opt-in enables only preview dataset create, tag, get, delete, list, and tag-read
paths. GA Evaluation and Optimization remain independent of that preview
surface.

Configuration-bundle encryption is caller-owned. Evaluation and Optimization
use caller credentials/FAS with regional `kms:ViaService` and the exact
`configurationBundleArn` encryption context for data-key, decrypt, and
re-encryption operations. `kms:DescribeKey` is a separate regional validation
permission because key-description calls do not carry the bundle encryption
context. The AgentCore service principal receives no configuration-bundle key
grant. Caller crypto for custom evaluators, batch evaluations, and
recommendations is independently scoped to the documented `evaluatorArn`,
`batchEvaluationArn`, and `recommendationArn` contexts; generic Bedrock/S3
storage access is never used as an AgentCore authorization shortcut. Preview
dataset KMS access is separately conditional and intentionally cannot require
context on reads because AgentCore dataset downloads use presigned S3 URLs.

Optimization recommendations are immutable proposals. An approval must match
the proposal SHA-256 digest before an A/B test starts. Winner selection requires
minimum sample size and, by default, statistical significance. Applying the
winner belongs to Prompt Management and CD after a separate review.

## Cross-capability compatibility

Evaluation remains modular by depending on ports:

| Integration | Evaluation emits/consumes | Implementing owner |
|---|---|---|
| Identity | attested service principal + scoped system job context | Identity/host |
| Observability | bounded provider/run events; normalized trajectories | Observability/host |
| Health | expiring quality signal | Health/host |
| FinOps | provider/operation quantities | FinOps/host |
| CI/CD | immutable suite artifacts and gate | CI/CD |
| Inference | injected judge call | Inference/host |
| Routing | content-free routing spans | Routing/Observability adapter |
| Runtime/Deployment | exact Harness/version/endpoint reference | Runtime/Deployment |

None of these implementations is imported by the package.

For model-backed system evaluation, the host first attests its workload and
binds a dedicated service principal/tenant, then adds the bounded job and
RunAuthority. This preserves Identity, FinOps, and Observability ownership
without forwarding or impersonating an interactive user.

Evaluation control-plane references are not runtime configuration. Consumer
restores CMK, role, ledger/checkpoint/output, result-group, and CRIS values for
deployment, CI/CD, campaigns, and teardown. Agent runtimes receive none of
those administration references; they only publish bounded telemetry.

## Consumer adoption

Consumer retains:

- `assets/evaluation/**` and suite membership;
- consumer outcome and synthetic-fixture projection;
- identity authority lifecycle for model-backed judges;
- judge prompt and safe result parser;
- concrete CloudWatch/FinOps/Health publication;
- AWS client construction and S3 score retrieval.
- exact Harness subject selection, bounded certification invocation, telemetry
  ingestion wait, one-CMK provider configuration, and Runtime/Deployment
  lifecycle integration.
- identity-scoped campaign and optimization composition, Consumer-owned
  resource tags, CMK propagation, restart-safe campaign checkpoint adoption,
  concrete CloudWatch publication, and FinOps attribution.

Consumer delegates:

- evaluator registry and bundle execution;
- provider requests, bounded polling lifecycle, normalization, and failover;
- online campaign lifecycle;
- optimization recommendation and experiment mechanics.

## Certification boundary

Local certification uses fixed datasets, fake provider chains, and injected
ports. The manifest carries adapter identifiers only; it does not import
provider SDKs or application code. Model-backed judging and managed campaigns
remain explicit, budgeted live probes rather than hidden local test behavior.
