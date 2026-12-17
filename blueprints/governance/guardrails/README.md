# agentic-guardrails

Reusable safety enforcement for agentic applications, independent of business
logic and deployable a-la-carte.

> **Target (plan CTL-9, EXE-2, EXE-5):** Control defines the guardrails (hub set plus spoke additions) and Execution enforces them with `ApplyGuardrail` on the Gateway model route. Guardrails are off by default in demo and on in prod. No direct Bedrock calls: every model call goes through the shared Gateway. Today's code still supports the direct Converse path described below. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Detects, redacts, or blocks PII and malformed/untrusted input locally.
- Composes and validates Amazon Bedrock Guardrails capabilities before deploy.
- Applies managed guardrails through Converse, selective `guardContent`, or
  `ApplyGuardrail`.
- Converges account-level Bedrock guardrail enforcement without making Gateway
  own safety mechanics.
- Invokes current `InvokeGuardrailChecks` directly for local probes and
  non-Gateway boundaries.
- Certifies AgentCore Policy safety promotion with consumer-injected benign,
  blocked-input, and blocked-output canaries plus fresh native policy metrics.
- Supplies validated AgentCore Policy safety-check descriptors; the Policies
  capability owns Dogwood effects/materialization and Gateway supplies target
  action groups.
- Emits content-free decision evidence through an injected observability sink.

## Ownership structure

| Owner | Modules | Responsibility |
| --- | --- | --- |
| `detection/` | `pii`, `input`, `engine` | AWS-free PII, prompt-attack marker, sanity, and contract-shaped checks. |
| `managed/` | `composition`, `converse`, `bedrock`, `enforcement` | Bedrock capability validation, invocation bindings, resource lifecycle, and account enforcement. |
| `integrations/` | `agentcore`, `agentcore_rollout`, `evidence` | AgentCore Policy descriptors, discriminatory rollout certification, and payload-free observability integration. |

Legacy flat modules are compatibility exports only. New code imports from the
ownership package.

## A-la-carte use

```python
from agentic_harness.governance.guardrails.detection import enforce, redact

safe_text = redact(text, detectors=("email", "us_ssn"))
enforce(a2a_payload, detectors=("email", "us_ssn", "credit_card"))
```

```python
from agentic_harness.governance.guardrails.managed import guard_content, guardrail_config

config = guardrail_config("gr-123", "4", trace=False)
source = guard_content("verified evidence", qualifiers=("grounding_source",))
query = guard_content("is this supported?", qualifiers=("query",))
```

```python
from agentic_harness.governance.guardrails.integrations import (
    AgentCorePolicyGuardrailCheck,
    AgentCoreSafeguard,
)

# Policies owns the surrounding forbid/permit/effect and deployment lifecycle.
check = AgentCorePolicyGuardrailCheck(
    safeguard=AgentCoreSafeguard.PROMPT_ATTACK,
    categories=("PROMPT_INJECTION",),
    context_paths=("context.input.prompt",),
    threshold=0.8,
)
native_checks = check.as_dogwood_checks(region="us-west-2")
```

## Consumer adoption

Consumer uses all applicable layers:

- `example_application.app.guardrails` is the application composition over deterministic and managed
  modules.
- extraction sanity and prompt-attack checks run before model reasoning;
- context contracts minimize fields and deterministic guardrails inspect values
  before A2A egress;
- direct Converse calls pin the deployed numbered guardrail version;
- foundation deployment converges the Guardrails-owned regional account
  singleton only when a consumer explicitly selects account scope and compatible
  Bedrock Runtime model IDs, persists its exact config id through Config capability
  references, and removes only that owned singleton during hard teardown;
- IAM pins direct-runtime callers to the exact partition, Region, account,
  guardrail id, and numbered version;
- Consumer selects exactly one managed-check backend per Gateway target.
  AgentCore Policy Authoring currently marks the bedrock-mantle chat connector
  guardrail policy as non-translatable, so Consumer uses `inline_checks` after
  identity/routing authorization: input prompt/content checks before dispatch
  and output harmful-content checks before response release. Consumers can
  independently enable sensitive-information blocking at public egress;
  Policies stages them in `LOG_ONLY`, then keeps the Guardrail policies
  `ACTIVE` while Cedar/temporal authorization remains independently
  `LOG_ONLY`;
- promotion requires benign success plus independent named input/output
  canaries. Every unsafe canary must produce a fresh `LogOnlyMatches`,
  `DenyDecisions`, or `SuppressOutputs` increment scoped to the exact policy ID
  and `ToolName`/action group, and a consumer-injected Observability verifier
  must join that invocation's opaque reference to the exact provider trace and
  policy span. Consumer supplies the AWS query transport and synthetic values;
  Guardrails owns the fail-closed proof obligations;
- the Bedrock resource uses the current `STANDARD` content/denied-topic tier
  with the explicit US guardrail cross-Region profile; reusable defaults remain
  `CLASSIC` unless a consumer deliberately supplies a profile;
- Consumer itself selects application scope because production inference uses
  Gateway/Mantle; its direct Runtime path attaches the numbered Guardrail and
  Gateway safety comes from ACTIVE managed inline checks after authorization
  because Policy Authoring marks the connector schema non-translatable;
- interventions route to HITL;
- the foundation deployment encrypts the guardrail with the retained AgentCore
  KMS key and CloudTrail includes Bedrock Guardrail data events.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[BEST_PRACTICES.md](./BEST_PRACTICES.md),
[BOUNDARIES.md](./BOUNDARIES.md), and
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md).

## Certification

The application-neutral `certification/manifest.json` registers local detector
behavior, ownership/import checks, public contracts, Config consumption, safety
contracts, and content-free telemetry. Downstream consumers own the probes that
prove they apply Guardrails outputs.
