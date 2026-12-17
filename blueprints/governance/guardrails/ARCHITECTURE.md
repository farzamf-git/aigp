# Architecture

> **Target (plan CTL-9, EXE-2, EXE-5):** the direct Bedrock Converse branch below goes away; every model call goes through the shared Gateway. Control defines the guardrails and Execution enforces them; off by default in demo, on in prod. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

## Ownership map

```text
agentic_harness.governance.guardrails/
├── detection/
│   ├── pii.py          detector registry, scan/redact/enforce
│   ├── input.py        prompt-attack markers and hard sanity checks
│   └── engine.py       agentic_harness.shared.contracts.Guardrail adapter
├── managed/
│   ├── composition.py  supported capability combinations and fail-fast rules
│   ├── converse.py     guardrailConfig, guardContent, intervention parsing
│   ├── bedrock.py      resource lifecycle and ApplyGuardrail
│   └── enforcement.py  account-level enforced-guardrail convergence
├── integrations/
│   ├── agentcore.py    safety descriptors consumed by AgentCore Policy adapters
│   ├── agentcore_rollout.py
│   │                   discriminatory LOG_ONLY/ACTIVE certification
│   └── evidence.py     payload-free decision envelopes
└── config.py           compatibility export; agentic_harness.shared.config owns settings
```

## Runtime flow

```text
user / document / tool / memory / agent output
                    |
                    v
       Contracts: explicit typed context
                    |
                    v
       Guardrails detection (local, always available)
                    |
          +---------+----------+
          |                    |
          v                    v
  direct Bedrock         AgentCore Gateway
  Converse               authenticated network boundary
  guardrailConfig              |
  (optional account            +--> ACTIVE AgentCore Policy safety checks
   enforcement for             |    (descriptor from Guardrails;
   compatible consumers)       |     policy effect from Policies)
          |                    |
          +----------+---------+
                     v
            normalized intervention
                     |
       +-------------+-------------+
       |                           |
       v                           v
  HITL/escalation          Observability evidence
  application-owned       payload-free, identity-correlated
```

Gateway owns interception, target routing, and authentication. The foundation
deployment calls `managed.enforcement`; Gateway does not implement Bedrock
safety APIs. Account enforcement protects documented direct Bedrock Runtime
Invoke/Converse APIs, not the Gateway `bedrock-mantle` connector. AgentCore
Policy is preferred when Policy Authoring can translate a target schema. For
the current bedrock-mantle chat connector it reports the guardrail requirement
as non-translatable, so Consumer selects the mutually exclusive managed
`InvokeGuardrailChecks` application boundary. IAM separately authorizes covered
direct-runtime callers to use the configured guardrail. An explicit
`bedrock:GuardrailIdentifier` deny is appropriate only for application-scoped
request paths that can attach that identifier; account enforcement automatically
evaluates covered model traffic. Policies owns Cedar effects and consumes
`integrations.agentcore` descriptors. Observability owns transports, storage,
queries, and identity correlation.

Guardrails validates `ContentFilter`, `PromptAttack`, and
`SensitiveInformation` inputs for both supported backends. Policies wraps them
in Dogwood effects only for a translatable native target. Consumer's
`inline_checks` adoption runs after route/identity authorization, before
Gateway dispatch, and before output release. It is an application boundary,
not a Gateway interceptor, and it cannot run concurrently with an equivalent
native policy.

The reusable `integrations.agentcore_rollout` mechanism resolves exact policy
IDs for each named blocked-input/output canary, records per-invocation
CloudWatch baselines, and requires fresh native `LogOnlyMatches`,
`DenyDecisions`, and `SuppressOutputs` increments with the exact
`ToolName`/action-group dimension. Metrics are paired with a provider-neutral
evidence port: Consumer's AWS Observability adapter maps each unique opaque
invocation reference to one provider trace and requires that trace to contain
the exact policy ID and action group. Guardrails owns these fail-closed
invariants; Consumer owns Gateway transport, AWS query transport, and canary
strings.

## Managed capability constraints

- Content, denied-topic, word, sensitive-information, prompt-attack, and
  contextual-grounding safeguards can be used in Bedrock Guardrails.
- `CLASSIC` and `STANDARD` content/denied-topic tiers are modeled explicitly.
  `STANDARD` requires a guardrail cross-Region profile. Content-filter input
  and output modalities, actions, and enablement are explicit rather than
  inherited from changing service defaults.
- Contextual grounding requires selective content qualification: sources use
  `grounding_source`, the user question uses `query`.
- Automated Reasoning is detect-only, requires a versioned reasoning policy and
  a matching guardrail cross-Region profile, and is not valid in
  account/organization enforced guardrails.
- AgentCore guardrails-in-policy supports content filter, prompt attack, and
  sensitive information checks. It uses FAS from the Gateway execution role and
  requires `bedrock:InvokeGuardrailChecks`.
- Production bindings pin numbered guardrail versions and disable sensitive
  guardrail trace output.

## Consumer deployment

```text
retained KMS foundation
        |
        v
AWS::Bedrock::Guardrail -- AWS::Bedrock::GuardrailVersion
 STANDARD + US profile             |
        |                           |
        +---- outputs ------------+
                    |
             Config AIGP overlay
                    |
          direct Converse + pinned guardrailConfig
                    |
                    +--> Gateway native Guardrail policies
                         staged LOG_ONLY, promoted ACTIVE
                         Cedar/temporal remain LOG_ONLY
```

CloudFormation owns the guardrail resource; the reusable deployment mechanism is
in Guardrails and the Consumer template owns Consumer-specific denied topics and
PII choices. The reusable platform can additionally converge the regional
account singleton when a different consumer explicitly selects account scope
and supplies compatible direct Bedrock Runtime model IDs.

## Certification boundary

The manifest is loaded by the testing suite and is never imported by the
runtime package. Its adapters exercise deterministic local behavior and public
ports without AWS credentials. Managed or rollout certification remains a
separately selected live probe owned by the adopting consumer.
