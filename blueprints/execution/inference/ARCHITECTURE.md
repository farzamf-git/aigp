# Architecture

## Ownership

```text
Config ─┐
Contracts ──▶ Routing selects InferenceTarget(endpoint, api, model, region)
Registry ─┘                         │
Identity/Policies authorize ────────┤
Prompts resolve ────────────────────┤
Cache/FinOps gate ──────────────────┤
                                    ▼
                         agentic-inference
                   capability check + normalization
                                    │
                 ┌──────────────────┼──────────────────┐
                 ▼                  ▼                  ▼
          Bedrock Runtime    Bedrock Mantle    AgentCore Gateway
          provider adapter   provider adapter  integration adapter
                                                    │
                                         Gateway-owned transport,
                                         auth, policy, quota, wire API
                                    │
                                    ▼
                      normalized result + usage/evidence
```

Inference never changes the selected endpoint. Routing may retry the same
target or advance to another governed target; Gateway failures never trigger a
hidden direct-Bedrock fallback inside Inference.

## API and endpoint matrix

| API | Bedrock Runtime | Bedrock Mantle | AgentCore Gateway |
| --- | --- | --- | --- |
| Converse / ConverseStream | Native | No | Canonical request through injected translation |
| InvokeModel / stream | Native provider payload | No | Optional native adapter |
| Responses | Compatible operation | Compatible operation | Native Gateway inference route |
| Chat Completions | Compatible operation | Compatible operation | Native Gateway inference route |
| Messages | Compatible operation | Compatible operation | Native Gateway inference route |

The capability catalog fails closed for unsupported model/API/endpoint
combinations and removes only catalog-proven incompatible parameters.

## Dependency direction

```text
agentic-contracts ───────────────┐
agentic-config ──────────────────┤
agentic-aws ─────────────────────┤
agentic-guardrails ──────────────┼──▶ agentic-inference
agentic-observability ───────────┘            ▲
                                              │ injected port
agentic-gateway ──────────────────────────────┘

consumer adapters ──▶ routing + inference + gateway
```

The optional Gateway adapter accepts callables and does not import Consumer.
`agentic-gateway` remains the owner of HTTP/SigV4 transport, target definition,
identity/policy enforcement, and provider wire translation.

## Consumer adoption

```text
Consumer Converse request
  ├─ identity + journey scope
  ├─ prompt/memory prefix
  ├─ routing target selection
  ├─ per-target authorization, cache and FinOps
  └─ InferenceInvocation
       ├─ production: agentcore_gateway + converse
       └─ explicit local tests: bedrock_runtime + converse
```

Configuration is split by owner:

- `settings.inference`: API defaults and invocation limits.
- `settings.routing.targets[*]`: endpoint/API/model/region and resilience chain.
- `settings.gateway`: Gateway transport/policy/quota controls.
- `settings.caching.prompt_enabled`: prompt-cache policy.
