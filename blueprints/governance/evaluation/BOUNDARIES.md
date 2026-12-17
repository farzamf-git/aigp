# AIGP Evaluation Boundaries

## Owned by Evaluation

- Dataset, case, trajectory, score, result, run, suite, and budget contracts.
- Dataset source, trajectory source, evaluator, judge, and result-sink protocols.
- Strict portable bundle validation and evaluator allowlisting.
- Deterministic correctness, operations, identity, routing, and architecture
  evaluators.
- Model-judge and calibration evaluator mechanics over an injected scorer.
- Evaluation matrix execution, aggregation, baseline comparison, gating, and
  portable reports.
- Generic launch, bounded polling, terminal-state classification, and typed
  failures for asynchronous managed evaluation jobs.
- Local in-memory provider.
- AgentCore and Bedrock pass-through clients, job request mechanics, and result
  normalization over injected dependencies.
- Availability-only provider failover.
- Non-production shadow/canary campaign lifecycle.
- Optimization proposals, approval binding, A/B experiment request mechanics,
  and winner selection.
- Privacy-safe lifecycle evidence and typed integration ports.
- Exact, read-only verification of a configured managed subject.
- Manifest-bound cleanup of Evaluation-owned AgentCore resources, Bedrock
  evaluation jobs, and each job's exact output prefix.

## Owned by the adopting application

| Concern | Application responsibility |
|---|---|
| Dataset content | fixtures, expected values, labels, suite membership |
| Quality policy | business thresholds, release budgets, baselines |
| Privacy | domain-to-trajectory projection and redaction |
| Judge | prompt, model choice, output parser, domain rubric |
| Identity | workload/job authority and credential lifecycle |
| AWS clients | SDK construction, retry/timeouts, credential source |
| Provider status mapping | binding provider calls and selecting explicit terminal states |
| Managed inputs | safe AgentCore projection, exact online time/session window, Bedrock S3 dataset |
| Provider output | retrieving and parsing Bedrock S3 output |
| Telemetry | concrete logs, metrics, Transaction Search indexing, references, retention |
| Encryption | selecting and provisioning the shared Evaluation CMK |
| Health/FinOps | concrete signal and usage publishers |
| Promotion | CI/CD decision and applying an optimization winner |
| Harness lifecycle | Runtime/Deployment creates versions/endpoints and deletes them |

## Dependency constraints

`agentic_harness.governance.evaluation` may import:

- Python standard library;
- Pydantic;
- `agentic-contracts`;
- `agentic-config`.

It must not import:

- `app` or consumer domain modules;
- boto3/botocore;
- concrete Identity, Observability, Health, FinOps, Inference, Routing, CI, or
  CD implementations;
- deployment templates, credentials, or environment-specific settings.

## Compatibility boundary

Legacy package-root exports and module paths remain source-compatible where they
are public. Compatibility modules contain exports only; new behavior belongs in
the ownership package. Compatibility is not permission to reintroduce
cross-concern implementation into a flat module.

## Certification ownership

Evaluation certifies deterministic scoring, provider normalization/failover,
artifact contracts, and invocation of its public integration ports. It does not
certify pipeline promotion, route selection, inference execution, health
persistence, or FinOps settlement; those providers and consumers retain their
own proof obligations.
