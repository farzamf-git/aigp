# agentic-inference

Invoke exactly one already-selected model endpoint, API, and model.

Target (plan CTL-3, EXE-2): in AIGP use cases every model call goes through the Gateway inference target, with models from the Control catalog; use cases make no direct Bedrock calls. The direct Bedrock Runtime paths below stay for library use and tests. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Defines endpoint/API capability checks and safe request normalization.
- Invokes Bedrock Runtime, Bedrock Mantle compatible APIs, or an injected
  AgentCore Gateway transport.
- Supports Converse, ConverseStream, InvokeModel, InvokeModelStream, Responses,
  Chat Completions, and Messages through ownership-specific adapters.
- Requires explicit output-token limits and normalizes usage across providers.
- Emits content-free request/outcome/token evidence with opaque identity and
  journey references.
- Applies an injected native Bedrock guardrail on direct Converse calls.

Inference does **not** select a model, retry across targets, authorize a caller,
implement Gateway transport, own prompts, or decide cache/budget policy.

## Structure

```text
agentic_harness.execution.inference/
├── capabilities/       model/API catalog and request normalization
├── invocation/         exact-target dispatcher, errors, usage, selected helpers
├── providers/
│   ├── bedrock_runtime/ Converse, streaming, InvokeModel, compatible APIs
│   └── bedrock_mantle/  Responses/Chat/Messages compatible client adapter
├── integrations/
│   └── gateway/         optional port adapter over Gateway-owned transport
├── testing/             provider-neutral fakes
├── config.py            portable invocation constraints
├── evidence.py          privacy-safe inference evidence
├── observability.py     default telemetry seams
├── converse.py          compatibility engine used by exact Converse helper
└── clients.py           Bedrock-specific aliases over `agentic-aws`
```

## Exact-target use

```python
from agentic_harness.shared.contracts import (
    InferenceApi,
    InferenceEndpoint,
    InferenceInvocation,
    InferenceTarget,
)
from agentic_harness.execution.inference import bedrock_runtime_client, invoke_selected_converse

target = InferenceTarget(
    target_ref="route-target:primary@v1",
    endpoint=InferenceEndpoint.BEDROCK_RUNTIME,
    api=InferenceApi.CONVERSE,
    model_id="global.anthropic.claude-haiku-4-5-20251001-v1:0",
    region="us-east-1",
)
result = invoke_selected_converse(
    InferenceInvocation(
        target=target,
        payload={
            "messages": [{"role": "user", "content": [{"text": "Hello"}]}],
            "inferenceConfig": {"maxTokens": 256},
        },
    ),
    bedrock_client=bedrock_runtime_client("us-east-1"),
)
```

For an AgentCore Gateway target, the selected target must carry
`endpoint=agentcore_gateway` and `gateway_target_ref`; the consumer injects the
Gateway-owned transport. The exact-target helper never falls back around
Gateway, so policy cannot be bypassed.

## Integration contract

1. Routing selects the ordered target chain and owns cross-target resilience.
2. Identity/policies authorize selection and every invocation attempt.
3. Contracts validate the provider-neutral invocation and response envelope.
4. Registry describes the target, endpoint, API, model, and contract.
5. Prompts resolve the target-compatible prompt before invocation.
6. Cache and FinOps run after authorization and before provider dispatch.
7. Inference invokes exactly the selected target.
8. Gateway owns authenticated transport and wire translation when selected.
9. Guardrails inspect the appropriate direct or Gateway-managed plane.
10. Observability records the complete decision without payloads or credentials.

Consumer adopts this flow in `src/example_application/agentic/inference/llm.py`; its production route
targets use AgentCore Gateway, while the explicit local test profile uses
Bedrock Runtime `direct_test_only`.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[BOUNDARIES.md](./BOUNDARIES.md),
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md), and
[BEST_PRACTICES.md](./BEST_PRACTICES.md). Local and provider-live proof
boundaries are documented in [CERTIFICATION.md](./CERTIFICATION.md).
The [logging acceptance recipe](LOGGING_ACCEPTANCE.md) separates endpoint
support, privacy decisions, configured destinations and measured delivery.
