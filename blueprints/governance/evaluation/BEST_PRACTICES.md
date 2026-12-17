# Evaluation Best Practices

## Datasets

- Version manifests and keep case IDs stable.
- Keep held-out regression cases separate from examples used to tune prompts.
- Include adversarial, denial, timeout, retry, abstention, failover, and
  multi-agent verification paths.
- Put application expectations and thresholds in the adopting application.
- Never auto-promote production traffic into a golden dataset.

## Evaluators

- Prefer deterministic checks for schemas, outcomes, authorization, routing,
  latency, tokens, tools, and architecture shape.
- Register evaluator kinds explicitly; never import a class named by untrusted
  bundle content.
- Use a model judge only for qualities that deterministic checks cannot express.
- Calibrate model judges against human labels before they gate a release.
- Fail closed when judge output cannot be parsed.
- Treat missing configured evidence as a failed control, not a pass.

## Trajectory evidence

- Project and redact at the application/Observability boundary.
- Retain bounded counts, ratios, statuses, and opaque references.
- Do not copy prompts, documents, tool arguments, credentials, identity values,
  or free-form model output into telemetry attributes.
- Evaluate both outcome and path: correct output through unauthorized or
  wasteful execution should fail.

## Provider use

- Inject and reuse clients with adaptive retries and bounded timeouts.
- Keep boto3 and credential creation at the composition root.
- Use AgentCore managed evaluation as the primary production-quality provider
  when its data source matches the use case.
- For AgentCore Harness, certify an immutable version through a named endpoint;
  never certify `DEFAULT` or an endpoint whose live and target versions differ.
- Bind Harness certification to explicit session IDs and the endpoint-derived
  trace service name, and re-verify the endpoint after the batch completes.
- Before launching a trace-bound batch, prove that the exact invocation session
  is indexed in CloudWatch Transaction Search. Query the Runtime's own log
  group for unified telemetry. Query `aws/spans` and independently require the
  exact Runtime-log event for split telemetry. Use bounded polling for delayed
  ingestion.
- Use Bedrock model evaluation for curated dataset/model comparisons.
- Default new Anthropic model-evaluation jobs to a geography-scoped inference
  profile with matching profile and routed-model IAM. Treat global routing as
  an explicit residency decision.
- Keep deterministic local evaluation available for development and visible
  degraded diagnostics.
- Fail over only on unavailability, invalid configuration, or transport
  failure—never because the score is unfavorable.
- Accept a successful AgentCore-to-Bedrock managed fallback only as degraded
  evidence with the exact attempt chain, an alert reference, and explicit
  approval before promotion.
- Do not claim that Bedrock model evaluation certified Harness behavior.
- Use one customer-managed Evaluation key for both Bedrock
  `customerEncryptionKeyId` and AgentCore `kmsKeyArn`.

## Campaigns

- Explicitly mark campaign datasets as synthetic, shadow, canary, or
  non-production.
- Use the same regression budget offline and online.
- Bound sampling rates and make campaign resources temporary.
- Bind every collection to its launch/end time range and, when available, exact
  run session IDs. Record that the versioned dataset is a reference and was not
  executed by an online trace campaign.
- Persist the immutable campaign handle between launch, collect, and teardown.
  Resume from its config ARN/ID, dataset identity, launch timestamp, sessions,
  ownership tags, and CMK rather than process-local memory.
- Apply the same exact project/environment/managed-by tags and configured CMK
  to every collection batch.
- Delete temporary online configurations after evidence is collected.
- Never write observed live payloads back into the source dataset.

## Optimization

- Treat recommendations as proposals.
- Support both system-prompt and tool-description recommendations.
- Bind human approval to the exact proposal digest.
- Preserve control and treatment configuration-bundle identities.
- Treat configuration-bundle encryption as caller-credential/FAS access. Scope
  data-key, decrypt, and `ReEncryptFrom`/`ReEncryptTo` permissions to the
  regional AgentCore endpoint and `configurationBundleArn` encryption context;
  grant `DescribeKey` separately for regional key validation, and do not add a
  broad service-principal bundle grant.
- Split custom-evaluator, batch-evaluation, and recommendation caller crypto
  into independent statements using the documented `evaluatorArn`,
  `batchEvaluationArn`, and `recommendationArn` encryption contexts. Keep
  Bedrock/S3 storage permissions separate from AgentCore FAS permissions.
- Grant the AgentCore service principal only the documented asynchronous key
  access: evaluator decrypt plus batch/recommendation data-key and decrypt,
  each scoped by source account and the matching resource ARN. Online
  evaluation configs and A/B tests do not receive standalone CMK grants.
- Keep preview dataset caller crypto conditional on application opt-in. Do not
  add source or encryption-context conditions to dataset read access because
  presigned S3 downloads do not send those values.
- Require sufficient sample size and statistical significance.
- Keep promotion in Prompt Management/CD with a separate reviewed decision.
- For target-based A/B tests, use exactly `C` and `T1`, one Gateway target path,
  and one online evaluation config per runtime endpoint.
- Require every evaluator to meet its safety floor before selecting a winner.

## Identity and privacy

- Run model-backed evaluation as a scoped system workload, not an identity
  bypass.
- Grant only the model, Gateway route, log, dataset, and output resources needed
  for the evaluation job.
- Follow the AgentCore service-authorization table per action. Scope
  get/update/stop/delete operations to their exact resource families.
  `StartBatchEvaluation`, `StartRecommendation`, and `CreateABTest` currently
  declare no resource type, so use `Resource: "*"` with supported global
  constraints such as `aws:RequestedRegion`; do not invent unsupported
  resource or request-tag conditions.
- Require ownership tags through the dependent `TagResource` permission only
  for create operations that AWS documents as depending on it. Do not attach
  request-tag conditions to `StartBatchEvaluation`, `StartRecommendation`, or
  `CreateABTest`, whose current action definitions do not expose that tagging
  dependency. Enforce their ownership through the request tags they support,
  exact manifests, and resource-tag conditions on supported lifecycle actions.
- Authorize accountless `evaluator/Builtin.*` ARNs for built-in AgentCore
  evaluators and account/Region-scoped ARNs for custom evaluators. Keep batch
  CloudWatch access to the documented read/query actions on explicit source log
  groups, except `GetQueryResults` and `DescribeLogGroups`, which require
  `Resource: "*"`. Because batch evaluation runs with caller credentials,
  grant its runner narrowly scoped create/write access to the exact
  application-owned custom result log group, never the reserved AgentCore
  evaluation-result namespace.
- Revoke temporary authority after the run.
- Use opaque safe references for build, release, journey, dataset, and workload
  correlation.
- Scope Harness subject reads to the exact Harness and endpoint ARNs.

## Observability, Health, and FinOps

- Emit provider, operation, status class, counts, score, and gate status.
- Avoid principal, case, dataset payload, or error-message metric dimensions.
- Publish an expiring Health quality signal so stale success cannot remain green.
- Attribute managed evaluation calls and jobs through FinOps.
- Bind model-backed system jobs to an attested service principal and a dedicated
  system tenant. Do not drop principal ownership merely because no human invoked
  the evaluation; complete ownership scopes are required before provider use.
- Ensure evidence failure cannot alter scoring, persistence, or gate outcome.

## CI/CD

- Run deterministic bundles without AWS credentials on every change.
- Use `agentic_harness.governance.evaluation.run_job_to_completion` for asynchronous managed
  Evaluation providers; CI consumes the resulting normalized run and does not
  own provider polling.
- Publish JSON, JUnit, and human-readable reports before failing the gate.
- Require managed-provider evidence for production promotion when configured.
- Keep baseline and threshold changes reviewable as production policy.
- Record immutable build, dataset, prompt, model, and configuration references.
- Treat AgentCore dataset management/runners and Insights as preview-only
  opt-ins. They must not enter the release profile silently. When preview
  datasets are disabled, omit dataset API IAM and dataset-specific KMS grants
  entirely.

## Managed lifecycle and quotas

- Keep an exact deployment manifest for every Evaluation-owned managed resource.
- Write the manifest entry immediately after each successful create/start
  response. Partition the durable encrypted ledger by the exact
  project/environment/managed-by owner tuple and fail the operation if the
  response omits its documented ID or ARN.
- Supply a deterministic provider-supported idempotency token before creation.
  If the AWS create succeeds but ledger persistence fails, compensate the exact
  returned resource immediately. If AWS cannot yet delete it, fail with the
  exact owner/resource reference needed for reconciliation; never return an
  untracked resource as success.
- Validate every teardown manifest ARN against the deployment account, region,
  exact resource ID, kind, and exact project/environment/managed-by tags before
  calling delete.
- Stop or disable active resources before deletion, delete consumers before
  producers, and wait until absence is confirmed.
- Consume the exact creation-time ledger as the authoritative inventory.
  Reconcile currently taggable AgentCore Evaluation resources and Bedrock
  evaluation jobs through paginated list plus exact `ListTagsForResource`
  matches to recover a create-succeeded/ledger-write-failed resource. Never use
  a name prefix as ownership, and keep preview datasets ledger-only until their
  tagging contract is GA.
- Stop owned Bedrock jobs, wait terminal, batch-delete them, and delete only
  their slash-bounded exact versioned output prefix inside the configured
  Evaluation output root, with expected bucket-owner enforcement.
- Inject that complete Bedrock lifecycle as the ownership-write compensation;
  deleting only the Bedrock job is insufficient because AWS retains evaluation
  output in S3.
- Retire an ownership-ledger record only after the resource and any bounded
  output are confirmed absent. A later retry must be able to finish ledger
  retirement when AWS deletion succeeded but persistence cleanup failed.
- Before deleting an AgentCore configuration bundle, wait through create/update.
  Where the GA read API exposes no status, require two identical version/update
  reads rather than guessing stability.
- Feed the validated owner plan into Deployment's immutable approved inventory
  and custom-cleaner extension; do not add a post-engine imperative sweep.
- Do not place Harness or Harness endpoints in the Evaluation teardown plan.
- Enforce current service constraints before calls: one batch service name, up
  to ten explicit log-group names, exactly one of evaluators or preview
  Insights, at most ten entries in that mode, two A/B
  variants named `C` and `T1`, and one Gateway target path.
- Capacity-plan around five concurrent batch evaluations and delete completed
  jobs before the 2,000-resource account limit.
- Persist every campaign collection batch ID/ARN in the durable campaign
  checkpoint. Compensate a newly created batch if the checkpoint update fails,
  and delete recorded batches before deleting their online configuration.
- Use conditional writes for mutable campaign checkpoints. Carry the exact S3
  entity tag across restore/update operations. Acquire an exclusive token-bound
  teardown claim with a bounded lease before AWS mutation, allow takeover only
  after expiry, and require the exact token to write the encrypted tombstone.
  If leases are not renewed, size them for bounded teardown and resume safely.
- AgentCore batch deletion retains per-session CloudWatch results. Apply a
  bounded retention policy only to an exact application-owned custom
  Evaluation result log group outside the reserved service namespace. Batch
  evaluation writes with caller credentials, so scope its role to the exact
  stream ARN instead of adding a service-principal delivery resource policy.
  Never delete or change retention on the source agent trace log group.
- Treat global cross-Region inference as an explicit data-residency decision.
  Fail closed in affected source Regions unless the adopting application records
  affirmative acceptance.
- Keep Evaluation administration references out of agent-runtime environments.
  CMKs, control-plane roles, persistence/output roots, result-group names, and
  CRIS acceptance belong to deployment, CI/CD, campaign, and teardown
  processes; runtimes should only emit bounded telemetry.

## Certification

- Run deterministic evaluators and schema checks before any model-backed judge.
- Keep model, token, time, and cost budgets explicit on every live probe.
- Use fake implementations for Identity, Observability, Health, FinOps,
  Inference, and Routing ports in local certification.
- Let CI/CD certify consumption of Evaluation artifacts; do not reverse that
  edge in this manifest.
