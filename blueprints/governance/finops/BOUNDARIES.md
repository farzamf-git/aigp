# Boundaries

## This package owns

- Cost-allocation and usage-event vocabulary.
- Versioned rate-card snapshots and exact estimation.
- Per-request and aggregate monetary budget decisions.
- Reservation, commit, release, and reconciliation protocols.
- In-memory and DynamoDB budget ledgers.
- In-memory usage delivery, a Data Firehose append adapter, and an optional
  DynamoDB transactional-outbox capability. AWS production uses the outbox;
  application roles do not write Firehose directly.
- Provider-neutral billed-cost and AWS budget ports.
- Read-only Cost Explorer normalization and deterministic grouped totals.
- AWS Budgets create/update/read adaptation through its global endpoint.
- Estimate-versus-billed reconciliation arithmetic.
- AgentCore Harness/Runtime attribution contracts and Runtime vended-usage
  normalization, deployment-inventory schema, and asynchronous reconciliation
  protocol.
- Deterministic shared-cost allocation.
- Safe integration adapters and low-cardinality FinOps telemetry.
- Optional budget/usage evidence over `agentic_harness.shared.contracts.TelemetrySink`.

## This package does not own

- Authentication, authorization, Cedar policy, credentials, or consent.
- Gateway TPM/RPM controls or target execution.
- Registry discovery or target ownership.
- Route selection, retry, failover, or circuit breaking.
- Prompt, contract, guardrail, cache, memory, runtime, or evaluation policy.
- Provider price approval or business budget amounts.
- AWS account cost analysis, recommendation generation, or automatic resource
  changes.
- CUR, FOCUS, Athena, QuickSight, Cost Anomaly Detection, or Billing View
  lifecycle.
- Cost Explorer or AWS Budgets service availability and account enablement.
- Product-specific unit economics and shared-allocation drivers.
- AgentCore Runtime/Harness creation, versioning, endpoint promotion, compute
  selection, tagging execution, or SDK upgrades.
- Chargeback accounting entries or general-ledger integration.

## Dependency constraints

- Core imports only the standard library and Pydantic.
- boto3 is lazy and optional; all AWS adapters accept injected clients.
- Contracts evidence and Observability integrations are optional and use
  structural typing at the core boundary.
- AIGP packages never import consumer application packages.
- Durable events contain references and quantities, not prompts, tool
  arguments/results, applicant data, credentials, or bearer tokens.
- Evidence is emitted after budget/usage source operations and cannot influence
  allowance, reservation, reconciliation, or durable usage delivery.

## Ownership between modules

- **Gateway:** requests/tokens per minute and transport enforcement.
- **Routing:** permitted target ordering and failover.
- **Policies:** whether a caller may use a target or override a cost action.
- **Registry:** catalogued `cost_profile_ref`; no budget evaluation.
- **Observability:** trace/metric/log transport.
- **FinOps:** monetary estimate, reservation, usage fact, and reconciliation.
- **Config:** reusable selectors only; applications own concrete budgets,
  dimensions, rate cards, stack outputs, and Billing View bindings.
- **Deployment:** provisions and injects DynamoDB, Firehose, processor, KMS,
  secret, exact Bedrock billed-resource/IAM-principal attribution, optional
  supported-model-API inference profile, and reporting references; registers
  Runtime inventory; converges
  and tears down project/environment-owned per-Runtime Logs V2 delivery; and
  owns the separate billing-admin bootstrap phase.
- **Evaluation:** consumes its own budget and reports quality/value separately;
  FinOps does not decide whether quality is acceptable.

## Certification ownership

FinOps certifies pricing, reservation, allocation, reconciliation, evidence,
and telemetry adapters. It does not certify that a model, cache, route,
deployment, or evaluation reserves and settles usage correctly; each consuming
capability owns that integration edge.
