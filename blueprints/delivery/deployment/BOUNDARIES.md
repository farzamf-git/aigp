# Boundaries

## Owns

- Provider-neutral resource inventory, lifecycle plans, results, and evidence.
- Dependency validation and deterministic deployment/teardown ordering.
- Canonical plan digests for approval and correlation.
- Deploy, teardown, reconciliation, and rollback execution engines.
- Provider-neutral asynchronous create/stabilize/use/delete/verify-absent
  contracts and bounded lifecycle engine.
- Cleanup protocols, exact-resource ownership guards, and AWS service adapters.
- AgentCore Gateway/Registry child pagination, asynchronous deletion barriers,
  and immutable provider ownership proof.
- CloudFormation change-set mechanics, ECR artifact lifecycle, CodeBuild
  evidence, and RDS final-snapshot safety.
- Local and governed lifecycle profiles.
- Service-neutral prepared-review receipts, readiness requirements, exact
  review/approval binding, and an opt-in reviewed deployment profile.
- CloudFormation existing-stack preview/execute separation through an injected
  adapter; service prerequisites remain capability-owned.
- Structural integration ports for Identity/Policies, Observability, Health,
  Config, CD, and IAM.
- The hook-up kit generator (`deployment/hookup_kit.py`, plan BLD-1): template
  composition, per-stage parameter files, policy extraction and the kit digest;
  lint, guard, Access Analyzer and KMS signing arrive through injected ports.

## Does not own

- Application resource names, regions, account ids, stack lists, or guard token.
- Which resources are retained by a particular application's soft teardown.
- Application templates, parameters, deployment waves, or operator UX.
- Universal service preflight lists, production locks/durable pipeline
  attempts, release signature verification, or application E2E semantics.
- Native provider status schemas and SDK request construction; adapters map
  those into the shared lifecycle states.
- IAM trust/policy semantics; those belong to the IAM capability.
- Principal authentication or authorization policy; those belong to Identity
  and Policies.
- Runtime telemetry implementation; Deployment emits through Observability.
- Health semantics; Deployment asks the Health port to drain.
- Config persistence; Deployment resolves generated references through a port.
- CD promotion policy; Deployment presents an immutable digest for approval.
- AgentCore Runtime resources/default endpoint/version lifecycle; Consumer's
  `example_application.deploy.deploy.runtime` adapter and AgentCore starter toolkit own those.
- Named Runtime endpoints; Consumer's `example_application.deploy.deploy.promote` owns those.
- Capacity-provider provisioning and EC2/storage selection remain Runtime-owner
  semantics. Deployment accepts an explicit optional Instances profile and
  coordinates inventory, authorization, drain, evidence, ordering, and teardown.
- AgentCore Harness, Browser, Code Interpreter, and Payments until a consumer actually
  provisions them and contributes explicit resource contracts and cleaners.

## Dependency direction

The Delivery capability depends on `agentic_harness.shared.config` primitives and the Python standard
library. AWS SDK imports remain lazy. It must not import application packages or
peer capability implementations.

```text
Identity / Policies / Observability / Health / Config / CD / IAM
                       host adapters
                            |
                            v
                    agentic-deployment ports
                            ^
                            |
                       application
```

The application composition root creates adapters implementing these protocols.
This prevents cycles and permits a-la-carte adoption.

## Consumer obligations

A consumer must:

- provide exact inventory rather than account-wide discovery;
- establish dependencies and soft-retention intent;
- pass opaque identity/correlation references, never credentials;
- inject governed ports in production;
- keep generated infrastructure references current;
- use IAM through its public lifecycle port;
- treat hard teardown as a separately authorized operation.
- capture exact AgentCore name/ARN/account/Region/tag facts before approval and
  reject drift before mutation.
- expose provider-live certification through public plans/ports; never let
  Testing discover or delete resources directly.

Consumer fulfills these obligations in `src/example_application/deploy/deploy/deployment_inventory.py`
and `src/example_application/deploy/deploy/deployment_lifecycle.py`. Its hard teardown runs every
selected resource through one governed plan. Its high-level preparation freezes
owner-specific lifecycle ports with the exact resource scope before approval;
the executor consumes that same prepared object. Compatibility wrappers exist
only for stable imports; Consumer must not call underscore-prefixed sweeper
methods.

Deployment coordinates owner lifecycle ports for Runtime, Policies, Evaluation,
Identity, Cache, routing, durable execution, and IAM. It does not absorb their
business semantics. Consumers must also bind exact Config-manifest audit
bucket/KMS references and authenticated-principal/CloudTrail-correlatable
request evidence.
