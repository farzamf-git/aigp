# Reviewed deployment checkpoint

AIGP borrows COA's prepare → review → execute → verify pattern through an
opt-in `reviewed_profile()`. Applications keep topology, operator commands,
pipeline scheduling, environment serialization, and test selection. The
existing DeploymentEngine remains the execution owner; CI, CD, and Testing
retain their current responsibilities.

## Flow

1. The application declares inventory, target, prerequisites, recovery policy,
   and verification contract.
2. Existing CI builds, validates, signs, and publishes immutable deployables.
   The application verifies the signed release through existing integrations
   and resolves its exact inputs. Deployment does not rebuild.
3. The application binds `DeploymentReviewIntent` to the plan, then gathers
   readiness reports and provider previews through injected ports.
4. The application persists a completed `DeploymentReviewReceipt` and binds it
   to the plan. External approval authorizes the resulting plan digest. The
   receipt is preparation evidence, never authority.
5. Deployment independently validates receipt and approval. Before each step,
   it authenticates the provider target, rechecks volatile prerequisites,
   compares baseline and prepared handle with reviewed facts, and checks
   validity immediately before execution.
6. Existing Testing runs required structural and functional checks. The
   application binds evidence to release, plan, and attempt and bridges it into
   existing CD gates. CD promotes genuinely isolated candidates; infrastructure
   changed in place has already affected the live environment.

There are no universal Docker, ECR, Bedrock, or quota checks. Capabilities
provide the readiness probes selected by the application. Runtime request
handling and HarnessComposition do not acquire deployment responsibilities.

## Public API composition

This application fragment uses adopter-provided inventory, immutable evidence
references, target, requirements, and ports. References carry SHA-256 digests
and identify versioned evidence; they contain no credentials or raw reports.

```python
from datetime import UTC, datetime, timedelta

from agentic_harness_delivery.deployment import (
    DeploymentEngine, DeploymentReviewIntent, DeploymentReviewReceipt,
    bind_review_intent, bind_review_receipt, build_deployment_plan,
    plan_digest, reviewed_profile,
)

intent = DeploymentReviewIntent(
    release=release_reference,
    target=target,
    verification=verification_reference,
    recovery=recovery_reference,
    requirements=requirements,
)
intent_plan = bind_review_intent(build_deployment_plan(inventory), intent)

# Application preparation, not authorization. Provider review objects may
# require explicitly scoped write permissions.
if preview_port.observe_target() != target:
    raise ValueError("provider session differs from declared target")
reports = tuple(
    readiness_port.check(requirement, target, now=datetime.now(UTC))
    for requirement in requirements
)
previews = tuple(
    preview_port.prepare(step, now=datetime.now(UTC))
    for step in intent_plan.steps
)
created_at = datetime.now(UTC)
receipt = DeploymentReviewReceipt(
    receipt_id=application_generated_receipt_id,
    intent_plan_digest=plan_digest(intent_plan),
    application_id=intent_plan.application_id,
    intent=intent,
    previews=previews,
    readiness=reports,
    created_at=created_at,
    expires_at=created_at + timedelta(minutes=30),
)
reviewed_plan = bind_review_receipt(intent_plan, receipt, now=created_at)

# Persist exact receipt/plan in an application-owned atomic store.
# receipt.model_dump_json() and model_validate_json(...) support separate,
# gitless preparation and execution processes.
# Obtain external approval for plan_digest(reviewed_plan).

engine = DeploymentEngine(
    executor,
    profile=reviewed_profile(),
    authorizer=authorizer, evidence=evidence, health=health,
    approval=approval, config=config, iam=iam,
    review=receipt, preview=preview_port, readiness=readiness_port,
)
result = engine.execute(reviewed_plan, authorization_context)
```

Reconstruct the plan from its exact stored inputs; execution recomputes its
digest. Load the specific receipt chosen for that plan, never an implicit
`latest`. Failed preparation must not expose a partial receipt as ready.

The application holds production environment serialization, records attempts
durably, and reconciles unknown outcomes before retry. A lock cannot cancel a
provider operation already accepted. Testing fixture locks need compatible keys
or explicit delegation.

## Binding and policy

Intent is bound before computing P0's digest. The receipt binds P0 plus release,
target, preview, readiness, verification, and recovery evidence. Binding the
receipt creates P1 by adding only reserved receipt metadata. Existing
`plan_digest(P1)` is approved; the receipt never contains P1's digest.

Validation rejects missing/extra/reordered coverage, changed inputs, unknown
schema fields, future/stale evidence, preview coverage gaps, and undeclared
removals/replacements. Required outcomes must be `passed`. Volatile reports
prove readiness during preparation and are refreshed before each step;
nonvolatile reports must remain within their declared age.

Reviewed executors implement `ReviewedDeploymentExecutor.execute_prepared`.
They invoke the engine's `before_mutation` callback after adapter inspection
and immediately before each provider write. The callback validates approval,
receipt, and prerequisite freshness again. Legacy executors remain supported
by the existing unreviewed profiles.

Release and verification references are bindings, not independent signature
proof or successful tests. Existing verification/gate adapters supply that
proof. Adopters must check expected functional results, including MCP `isError`,
and reject missing required tests. Provider success alone does not certify
workload behavior.

## Initial CloudFormation adapter

Public imports are under
`agentic_harness_delivery.deployment.provisioning.cloudformation`:

- `CloudFormationReviewRequest` freezes stack, region, inline JSON template,
  explicit service role, parameters, tags, and capabilities.
- `CloudFormationReviewAdapter` authenticates STS and CloudFormation through
  the same injected session, prepares an UPDATE change set, and re-inspects its
  exact handle. Preparation never executes it.
- `CloudFormationReviewedExecutor(adapter, receipt)` consumes exact receipt
  handles through DeploymentEngine and checks applied template, service role,
  parameters, capabilities, and tags after stabilization.
- `validate_cloudformation_parameters` checks resolved explicit values against
  declared patterns, allowed values, string lengths and numeric bounds. The
  reviewed request and Console hosting planner share this preflight; invalid
  content-addressed artifact keys stop before staging or change-set creation.
  List constraints apply to each trimmed member. Regex preflight uses a
  conservative ASCII-compatible subset and rejects unsupported syntax; provider
  validation remains enabled and authoritative.

Put `request.digest` in resource metadata under `deployment_inputs_digest`.
AWS target scope is `aws:<partition>:<account-id>`; principal reference is the
authenticated ARN. The environment label comes from trusted application
configuration, not information inferred from STS.

Version one supports **one existing, stable stack**, inline JSON templates of
at most 51,200 bytes, and explicit non-secret parameters. It rejects nested
stacks, custom resources in current or desired templates, macros, dynamic
references, unresolved effects, and implicit parameter defaults. Validation
stays enabled; unsupported behavior fails without a weaker fallback. Inspection
consumes every change-set page within a bound. Only a provider-confirmed empty
change set is a no-op.

The baseline binds stack metadata and its submitted template. It does not
independently establish physical-child configuration, available quotas,
artifact immutability, or permission sufficiency. Resource owners supply those
checks. Existing release verification and the adopter's artifact resolver must
prove that retrieved inputs belong to the exact immutable release.

`adapter.discard(preview)` deletes only the exact owned review handle.
It returns `True` after deleting an unexecuted review and `False` for retained
provider execution history. Completed/failed execution history is not treated
as an absent change set; executing or unknown states stop cleanup.
Preparation faults can leave review objects; the application records attempts
and reconciles their exact handles. There is no prefix sweep or stack deletion.
Production adopters inject `record_preparation(baseline, change_set_name)` into
the adapter to persist exact ownership before `CreateChangeSet`. Journal
failure prevents the write. After a lost response,
`discard_recorded(baseline, change_set_name)` resolves and validates only that
recorded object's account, region, stack, and request ownership before deletion.

Expired evidence, changed baselines/inputs, invalidated handles, or unsupported
effects require a new review and approval. Execution never recreates change
sets or rebuilds assets. Unknown execution outcomes require reconciliation.

## Compatibility and subsequent scope

Local and existing production profiles remain available. Review metadata
cannot bypass the checkpoint through a local profile. Injected approval
evidence is independently checked against digest, application, change,
executor, account/environment, ordered resource scope, and validity.

New review contracts have no mandatory AWS fields; service mechanics remain
behind ports. Existing authorization/approval contracts remain AWS-shaped.
This feature does not claim cloud-neutrality for the entire repository.

Fresh-stack creation, dependency waves, scoped deployment, automatic impact
selection, broader providers, and concurrency are subsequent increments with
explicit coverage and recovery contracts.
