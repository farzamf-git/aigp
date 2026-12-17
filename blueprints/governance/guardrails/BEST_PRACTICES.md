# Best Practices

## Map every untrusted surface

Guard user messages, retrieved content, tool results, memory reads, inter-agent
messages, and outputs. Context contracts whitelist fields; Guardrails inspects
the allowed values. Neither replaces the other.

## Layer local and managed controls

Run deterministic limits and PII egress checks even when Bedrock is unavailable.
Use Bedrock Guardrails for model-aware content, sensitive-information, denied
topic, prompt-attack, contextual-grounding, and Automated Reasoning checks.

Apply sensitive-information blocking at an actual egress boundary. Do not treat
an authorized, contract-validated internal record as public output merely
because an LLM produced it. Keep harmful-content checks active on internal
responses, minimize the inter-agent contract, and enforce PII minimization again
at API, MCP, logging, memory, and external-tool boundaries.

## Choose the correct Bedrock integration

> **Target (plan EXE-2):** no direct Bedrock calls on the platform; model calls use the Gateway model route, which applies the guardrail with `ApplyGuardrail`. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

- `guardrailConfig`: blanket Converse input/output protection.
- `guardContent`: selective protection; wrap every untrusted source, not only
  the user message.
- `ApplyGuardrail`: pre-screen tool, memory, retrieval, A2A, and batch content
  outside a model invocation.

Use synchronous streaming guardrails for sensitive workloads. Asynchronous
streaming can expose content before intervention and does not support PII
masking.

## Pin immutable versions

Use `DRAFT` only while testing. Production binds a numbered version. Deployment
must publish the version before enabling traffic.

## Select tiers, modalities, and actions explicitly

Use `STANDARD` when its broader language/code coverage and cross-Region data
path match the workload's residency requirements. It requires a documented
guardrail cross-Region profile. Otherwise choose `CLASSIC` explicitly. Declare
input/output modalities, `BLOCK` versus detection-only `NONE`, and whether each
direction is enabled; do not inherit changing service defaults.

## Keep production trace disabled

Guardrail trace can contain original sensitive matches. Use `trace=disabled` in
production. If temporarily enabled, treat the complete response as sensitive
and never emit it to ordinary logs or traces.

## Protect logs separately

PII masking does not sanitize model invocation logs. Encrypt log groups with
KMS, use restricted IAM, retention, CloudWatch Logs data protection, and avoid
logging requests/responses. Evidence should contain only categories, action,
stage, version reference, counts, and opaque correlation references.

## Treat Automated Reasoning as a verifier

Automated Reasoning returns findings and feedback; it does not block. Route
invalid/ambiguous findings to correction or HITL. Keep policies domain-specific,
test fidelity, pin policy versions, and do not combine Automated Reasoning with
account/organization guardrail enforcement.

## Tune from evaluations

Start contextual-grounding thresholds from an evaluated baseline rather than a
universal constant. Track false positives/negatives and use representative
annotated datasets. Denied topics need precise definitions and examples.

## Enforce, do not rely on caller discipline

Use account/organization enforcement for documented Bedrock Runtime
Invoke/Converse paths when callers might omit `guardrailConfig`; Bedrock then
automatically evaluates covered models. This does not cover the AgentCore
Gateway `bedrock-mantle` connector. Give direct-runtime callers scoped
`ApplyGuardrail` permission. Use IAM
`bedrock:GuardrailIdentifier` only for request paths that can carry the
identifier. AIGP directly implements application and regional-account
scope. Organization scope is an AWS Organizations policy lifecycle and must be
provided by a separate injected deployment adapter; it is rejected by the base
configuration until that adapter exists. Keep authorization policy in
IAM/Policies, not this package.

For AgentCore Gateway/Mantle, keep safety semantics in Guardrails and policy
effects in Policies. Bind checks to explicit target action groups and declared
`context.input`/`context.output` paths. Stage every definition in `LOG_ONLY`,
inspect correlated policy spans/metrics, then promote only Guardrail policies
to `ACTIVE` after a discriminatory cloud probe. A Gateway association in
`ENFORCE` is required for ACTIVE Guardrail policies; Cedar/temporal
authorization definitions can independently remain `LOG_ONLY`. The Gateway
execution role needs
`bedrock:InvokeGuardrailChecks`; do not add a duplicate custom interceptor.
Prompt-attack coverage should include `JAILBREAK`, `PROMPT_INJECTION`, and
`PROMPT_LEAKAGE`. Accept thresholds throughout the documented `[0, 1]` range
and tune them from observed policy scores rather than inventing a client-side
increment restriction.

Promotion must be discriminatory rather than a benign connectivity check.
Establish a pre-probe baseline, prove that known blocked input/output cases
produce fresh `LogOnlyMatches`, then prove ACTIVE input rejection and output
suppression with fresh `DenyDecisions` and `SuppressOutputs`. Resolve exact
policy IDs and require the exact `PolicyEngine` + `Policy` + `OperationName` +
`ToolName` metric dimensions through paginated CloudWatch `ListMetrics` plus
`GetMetricData`; never accept stale or cross-target aggregate evidence. Metrics
alone are insufficient under concurrent traffic. Give every canary a unique
opaque invocation reference and require an injected Observability verifier to
join it to one provider trace containing the exact policy ID and action group.
If the trace, policy span, or exact metric is absent or ambiguous, promotion
must fail closed.

## Respect quotas and Regions

`ApplyGuardrail` and individual policy text-unit quotas vary by Region. Resolve
current quotas during deployment readiness and request increases before load
tests. AgentCore policy guardrails have a narrower Region set than Bedrock
Guardrails and must fail deployment validation in unsupported Regions.
Use standard SDK retry mode with bounded attempts for `InvokeGuardrailChecks`;
do not hide sustained throttling or treat skipped checks as success.

## Treat account enforcement as a governed singleton

The account-level configuration is a regional singleton. Before converge,
compare its exact guardrail id and numbered version and refuse silent takeover.
Persist the returned config id in the Config capability infrastructure-reference
manifest. Hard teardown must re-read and re-verify ownership before deletion;
soft teardown retains it.

## Audit lifecycle and data-plane checks

CloudTrail management events cover guardrail create/update/delete/version
operations. Enable scoped `AWS::Bedrock::Guardrail` data events when
`ApplyGuardrail` evidence is required. Alarm on unexpected policy weakening.

## Certification

- Keep deterministic detector and contract probes offline.
- Resolve managed clients only in an explicitly selected live adapter.
- Prove evidence is content-free and fail-open without weakening enforcement.
- Do not register `integrates_with` metadata as an edge unless Guardrails
  actually consumes the provider's public port.
