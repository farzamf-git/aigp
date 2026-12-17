# Architecture

## Configuration ownership

CD feature settings belong to `agentic_harness_delivery.cd.config` (`BaseCdConfig`). Consumer
specializes and composes that model in `src/example_application/configs/settings.py`; `agentic-config`
is the common configuration foundation and does not own promotion behavior.

## Package layout

```text
agentic_harness_delivery.cd/
├── contracts/
│   └── models.py             provider-neutral immutable CD schemas
├── policy/
│   ├── artifact_binding.py   exact approved/applied deployable comparison
│   ├── certification_binding.py
│   │                         exact signed certification tuple comparison
│   ├── state_machine.py      explicit allowed-transition graph
│   └── errors.py             policy and lifecycle errors
├── orchestration/
│   └── coordinator.py        fail-closed promotion orchestration
├── evidence/
│   └── events.py             privacy-safe shared evidence adapters
├── integrations/
│   ├── ports.py              governance, deployment and observation ports
│   └── signature.py          pinned detached-signature verification adapter
├── profiles/
│   └── config.py             reusable CD configuration defaults
├── compatibility/            explicit historical import facades
├── models.py, coordinator.py, protocols.py, ...
│                              thin compatibility entry points only
└── __init__.py               stable package-level facade
```

Implementation belongs only in the ownership folders. Compatibility modules
contain no policy or orchestration logic and may only re-export owned symbols.
The repository-level `tools/detached-signature-verifier/` source also belongs
to CD and produces the verifier consumed by `integrations/signature.py`. It is
not an application tool or a deployment implementation.

## Signed certification-suite binding

```text
AIGP certification ─────sha256──┐
Adopter certification ──sha256──┤
Evaluation evidence ────sha256──┼─> CertificationSuiteBinding
Source tree ───────── fingerprint┤          │
Release artifact ───────sha256───┘          │ signed by CI
                                            v
                                SignedReleaseReference
                                            │
            preflight policy compares source revision + artifact digest
                                            │
                                            v
          ReleaseVerifier checks manifest digest, signature + evidence bytes
                                            │
                             exact match ----+---- mismatch/missing
                                  │                       │
                                  v                       v
                           authorization             fail closed
```

AIGP and adopter tools own execution and evidence production. CI owns
release signing. A provider adapter owns retrieval and hashing of referenced
evidence. CD owns only the immutable tuple and the pure consistency policy.
Therefore this integration does not import `agentic_harness_testing`, a workload, or an
AWS SDK, and it does not move deployment mechanics out of `agentic-deployment`.

## Immutable deployable binding

```text
SignedReleaseReference
  └─ deployable_artifacts[]
       ├─ artifact_id
       ├─ immutable_ref
       ├─ sha256 digest
       └─ media_type
                |
                | policy.artifact_binding_mode == EXACT
                v
CandidateDeployment.applied_artifacts[]
                |
                +-- identical set --------> candidate accepted
                |
                +-- missing/extra/changed -> rollback path
```

`RELEASE_ID` mode preserves the historical contract for gradual adoption.
`EXACT` is the production profile: CI must declare at least one deployable, and
the deployment port must report the exact applied set. Comparison is
provider-neutral and covers identity, immutable reference, digest, and media
type. It occurs immediately after candidate deployment and before post-deploy
gates or stable cutover.

## Verification claim scope

```text
post-deploy verification
        |
        +-- FULL
        |     ├─ exact approved/applied artifact binding required
        |     └─ workload alarm verification required
        |
        +-- RELEASE_POINTER
              ├─ verifies the release pointer and permitted metadata
              └─ cannot claim workload alarms or exact applied topology
```

`VerificationScope` is a claim boundary, not a convenience flag.
`BaseCdConfig.resolve_verification_contract()` is the single mapping from a
scope to its permitted and required claims. Consumers may select
`RELEASE_POINTER` for a deliberately narrow verification stage, but cannot
override the resulting claim booleans. The deployment plan persists this
immutable contract and the verifier rejects any CLI or environment selection
that differs from it.

Only `FULL` can satisfy controls that require workload alarms or exact
approved-versus-applied deployment binding, and a live full verification fails
unless both checks pass. `RELEASE_POINTER` omits those checks and records both
claims as false. Offline execution is local preflight evidence, not provider
certification.

## Detached signature verification

```text
signed payload + detached JWS envelope
       + trusted AWS Signer identity/job/profile
                         |
                         v
agentic_harness_delivery.cd.integrations.signature
                         |
             pinned executable + plugin + trust policy
                         |
                         v
verified payload/signature digests + VALID revocation status
```

The integration verifies the checksums of the verifier executable, AWS Signer
Notation plugin, and trust policy before execution. It then requires exact
payload/signature digests, trusted identity, signing-job reference,
profile-version ARN, cryptographic success, and valid revocation status. The
promotion core receives only the verified outcome.

## Layering

```text
agentic-contracts
        ^
        |
agentic-deployment       AWS deployment mechanisms
        ^                         ^
        |                         |
        +------ adapter ----------+
                   ^
                   |
              agentic-cd          promotion policy and state machine
                   ^
                   |
       workload CD composition    names, thresholds, concrete AWS services
```

`agentic-cd` is above deployment mechanics but calls them only through
`CandidateDeploymentPort`. A consumer can implement that port with
`agentic-deployment`, CodePipeline actions, Step Functions, or a test fake. This
keeps the state machine deterministic and AWS-independent.

The certification manifest mirrors these dependency arrows as consumer-owned
edges. Testing validates the local policy/state machine first, then an adopter
may bind the same probes to live promotion ports.

## State machine

The successful path is:

```text
REQUESTED
  -> RELEASE_VERIFIED
  -> AUTHORIZED
  -> PRE_DEPLOY_GATES_PASSED
  -> ROLLBACK_POINT_CAPTURED
  -> CANDIDATE_DEPLOYED
  -> POST_DEPLOY_GATES_PASSED
  -> PRE_PROMOTION_GATES_PASSED
  -> CANDIDATE_PROMOTED
  -> OBSERVING
  -> FINALIZING
  -> SUCCEEDED
```

When rollback capture is explicitly disabled by a non-production policy, the
state machine permits `PRE_DEPLOY_GATES_PASSED -> CANDIDATE_DEPLOYED`. Failures
before mutation terminate as `FAILED`. Failures after a rollback point may move
only through `ROLLING_BACK` to `ROLLED_BACK` or `ROLLBACK_FAILED`.

`require_transition` is the single transition authority. The coordinator cannot
invent a shortcut, retry a terminal result, or declare success without
observation and finalization.

## The call stack

`PromotionCoordinator.execute` is the single entry: verify → authorize → gate →
deploy → promote → observe → finalize. Post-deploy faults attempt rollback when
a rollback point exists; otherwise they terminate as `FAILED`. Ordinary faults
become terminal `PromotionResult`s; only invalid input raises.

```text
PromotionCoordinator.execute(request, policy) -> PromotionResult
├─ self._validate_request_policy(request, policy)        # environment/certification mismatch -> raise
├─ run = _PromotionRun(...)                              # state = REQUESTED
├─ verifier.verify(request.release, policy)              # -> require_pass -> RELEASE_VERIFIED | FAILED
├─ authorizer.authorize(request, policy)                 # -> AUTHORIZED | FAILED
├─ _run_gates(run, PRE_DEPLOY)                           # gate_evaluator.evaluate per requirement; required fail -> FAILED
├─ [policy.require_rollback_point] deployment.capture_rollback_point(...) -> ROLLBACK_POINT_CAPTURED
├─ try: deployment.deploy_candidate(...)
│     ├─ validate release/environment identity
│     ├─ enforce approved == applied deployables when EXACT
│     └─ transition CANDIDATE_DEPLOYED
│     except -> _rollback_or_fail(...)                   # deploy may have mutated -> rollback path
├─ _run_gates(POST_DEPLOY) / _run_gates(PRE_PROMOTION)   # fail -> _rollback_or_fail_from_run
├─ deployment.promote_candidate(...) -> CANDIDATE_PROMOTED
├─ observer.observe(...) -> OBSERVING
│     └─ _observation_passes (samples/failures/duration) fail -> _rollback_or_fail_from_run
├─ transition(FINALIZING); deployment.finalize(...)
└─ run.transition(SUCCEEDED); return run.result()        # terminal

_rollback_or_fail(run, *, stage, code, evidence)
├─ [rollback_point is None] -> transition(FAILED)                       # terminal
├─ transition(ROLLING_BACK); deployment.rollback(...)
└─ [PASSED] -> ROLLED_BACK | else -> ROLLBACK_FAILED                    # terminal

# every run.transition calls require_transition(current, target) -> InvalidStateTransition if not allowed
# injected ports normalize exceptions to ERROR evidence (error_type only); recorder mirror is best-effort
```

## Gate integration

`EnvironmentPolicy.gates` is an ordered list. A consuming application binds gate
names to reusable capabilities without creating hard imports:

| Gate example | Typical reusable integration |
| --- | --- |
| `release-evaluation` | `agentic-evaluation` report and thresholds |
| `contract-compatibility` | `agentic-contracts` validation |
| `principal-authorized` | normally the dedicated `PromotionAuthorizer` using identity/policies |
| `budget-approved` | `agentic-finops` |
| `targets-approved` | Registry and Gateway target definitions |
| `prompt-policy-guardrail-match` | Prompt, policy and guardrail digests |
| `candidate-health` | `agentic-health` |
| `durable-drain-safe` | durable execution compatibility/drain status |

The gate evaluator receives a frozen `PromotionContext` containing only the
request, policy, current state, opaque deployment references and prior evidence.
It cannot mutate orchestration state.

## Evidence model

Every control and deployment action returns immutable, bounded evidence:

- normalized kind and outcome;
- producer and timestamp;
- optional artifact/report reference;
- scalar, PII-free attributes.

Transitions reference evidence IDs rather than embedding reports. The final
`PromotionResult` contains the complete ordered evidence and transition history.
An optional recorder may mirror these to observability or an audit store. Mirror
failure does not rewrite the delivery decision or erase in-memory evidence.

## Identity-aware evidence bridge

```text
application composition
  └─ raw identity/journey/release IDs
       └─ keyed purpose separation
            └─ DeliveryEvidenceContext[SafeReference...]
                   |
PromotionCoordinator -> EnvelopePromotionRecorder -> TelemetrySink
                   |
                   +-> release verification evidence
                   +-> promotion control/transition evidence
                   +-> terminal promotion evidence
                   +-> bounded adoption evidence
```

The bridge depends only on `agentic-contracts`. It does not import Identity,
Observability, Core, Consumer, AWS SDKs, or telemetry exporters. Existing
`PromotionEvidence` remains the state-machine result; shared envelopes are a
privacy-safe operational mirror.

## Fault handling

External exceptions are normalized to `ERROR` evidence using only the exception
class, never the raw message. Required controls fail closed.

Candidate deployment is treated as possibly mutating even when it raises.
Therefore, if an exact rollback point exists, a deployment exception enters the
rollback path. Rollback failure is a separate terminal state requiring operator
attention; it is never reported as an ordinary failed promotion.

## AWS adoption pattern

The consumer workload keeps CodePipeline as the source, scheduling, change-set,
and manual-approval control plane. The Deploy action invokes a CodeBuild project
that composes `PromotionCoordinator` with workload adapters:

```text
CodePipeline approval
        |
        v
CodeBuild promotion host
        |
        +-- AWS Signer release verification
        +-- AIGP identity authorization
        +-- named cross-capability gates
        +-- CloudFormation rollback capture + change-set execution
        +-- CloudWatch observation
        +-- JSONL transition/evidence recorder
        |
        v
independent CodeBuild verification
        |
        +-- current-source live certification matrix
        +-- release/plan/promotion/history/rollback consistency
        |
        v
joined delivery certificate
```

CodePipeline does not execute the reviewed change set directly. This preserves
its native approval experience while keeping mutation, observation, and
automatic rollback inside the reusable coordinator's state machine. The final
verification stage consumes `promotion-result.json`, so pipeline success cannot
be confused with coordinator success.

The joined delivery certifier is deliberately outside the reusable state-machine
core. It is a read-only adoption control that verifies every artifact belongs to
the same release and source revision. The live matrix may be produced by
reversible workload probes, but the final join performs no deployment mutation.

Provider-specific adapters remain outside this package. They translate a signed
release manifest into `DeployableArtifact` contracts and translate provider
deployment outputs back into `CandidateDeployment.applied_artifacts`; the CD
policy never imports or interprets provider SDK types.

## Private package-consumer trust

```text
publisher principal ── exact source identity/tag ──> staging publisher
promoter principal  ── exact source identity/tag ──> release promoter

Admin/bootstrap role ─ exact source identity/tag ─┐
GitHub OIDC token ─ immutable repo ID + main/PR + aud ┼─> release-only read policy
Consumer CodeBuild ─ exact ARN + identity/tags ───┘
                                                    |
                                                    +─ CodeArtifact release read
                                                    +─ package metadata inspection
                                                    +─ KMS signature verification
```

Consumer trust is intentionally orthogonal to release mutation. GitHub and
CodeBuild receive dedicated IAM roles; neither is added to the existing
publisher, promoter, or bootstrap-reader trust documents. Their shared managed
policy is the single permission definition, while each role owns its
provider-specific authentication conditions. The CodeBuild role is conditional
and cannot exist until the adopter supplies its exact service-role ARNs.

The detailed trust and deployment contract lives in
[`blueprints/release/CONSUMER_TRUST.md`](../../release/CONSUMER_TRUST.md).
