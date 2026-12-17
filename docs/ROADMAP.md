# AIGP roadmap

What AIGP does today and the work left before a production deployment. The capability
backlog is in [blueprints/docs/ROADMAP.md](../blueprints/docs/ROADMAP.md); the switches that
turn the production profile on are in [production-hardening.md](production-hardening.md).

## What AIGP does today

- **SDKs.** Installable Python packages with typed contracts for identity, policy, guardrails,
  budgets, evaluation, inference, memory, retrieval, durable runs and delivery. Applications
  wire their own adapters; the SDK never imports an application.
  SDK 1.0.0 was released on 17 December 2026 and removed the old compatibility facades
  ([CHANGELOG](../blueprints/release/CHANGELOG.md)).
- **Gateway.** One Amazon Bedrock AgentCore Gateway in front of models and tools, with
  interceptors that enforce identity, policy, budgets and guardrails and fail closed.
- **Console.** A web app where each persona (builder, controller, operator) does its part: publish the Control hub, review and approve hook-ups, promote a use case from dev to
  test to prod, and read the evidence.
- **One-command environments.** An environment is one TOML file. The tools derive every stack,
  role and resource name from its name and deploy it with CloudFormation.
- **Sample use case.** The onboarding agent (in `examples/onboarding-agent/` in the public
  copy) is hooked up, promoted and checked end to end by the acceptance suite.
- **Demo profile.** Lighter tests, gate and contribution rules, with every plane feature kept.

## Remaining for production

### Hardening base

- Put the shared identity pool under infrastructure as code.
- Simplify the SDK and the onboarding path: merge small packages, cut the onboarding steps,
  run every Gateway interceptor in one pipeline.
- Make the last two preflight check families block a deploy instead of reporting.
- Add cfn-guard rules for the remaining templates.
- Re-check Cognito group membership on every mutation, not only at sign-in.

### Requests and lifecycle

- Make retries safe: a retried request never settles twice.
- Run the AIGP agents on AgentCore Runtime behind the Gateway, isolated from use-case agents.
- Finish the Console polish.
- Flow as data: each journey's steps and allowed transitions become a signed Control value,
  so the Console's order or a journey's steps can change without an API deploy. Approval,
  separation of duties and signing stay in code.

### Scale and evidence

- Budget slices and an asynchronous budget projection.
- Control health over time.
- Online evaluations and Cost and Usage Report 2.0 data.
- Complete teardown.

### Acceptance

- Run the production profile through dev, test and prod.
- Final clean-up of deprecated code.
- One production acceptance run.

### Turned on by the production profile

These are already built; the production profile switches them on:

- Separation of duties between submitter and approver.
- A durable backend for cancel and drain.
- A tool rate-limit policy for the policy session.
- Guardrails on by default.
- The Console-siblings version skew check blocks a deploy.
- Approvals signed with a KMS key.

### Known API gaps

- The ARN existence check reads only some resource types. S3, DynamoDB, AgentCore Gateway,
  Memory and Runtime, and Guardrails ARNs report "not checked" because the Console role has no
  read grant for them.
- A cached Token Vault token can be refused with `insufficient_scope`. It is watched, not fixed.
