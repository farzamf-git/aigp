# Architecture

## Layered traffic and budget controls

```text
Cedar                 static authorization
Dogwood               sequence + session count/cumulative constraints
Gateway rate limits   target/agent/user RPM, inference TPM, connections
FinOps                workflow/day/month monetary reservation and settlement
Provider quotas       service ceiling
```

`DogwoodSessionBudget` renders count and cumulative policies independently.
Cumulative values require a trusted producer reference; caller/model-declared
cost is not an authoritative budget.

The contract and renderer are reusable. The consuming application owns action
names, limits, windows, trusted value producers, and whether each policy is
staged or enforced.

## Ownership flow

```text
application-owned data
  identities | target contracts | registry descriptors | quotas | workflow rules
       |              |                    |                 |
       +--------------+--------------------+-----------------+
                                      |
                                      v
                           Policies AIGP contracts
                  +-------------------+-------------------+
                  |                                       |
                  v                                       v
      authorization + traffic               temporal ownership
      Cedar / TPM-RPM                       native Dogwood + host fallback
                  v                                       |
       validation/cedar_cli                               v
       local Cedar decision tests        session propagation / durable projection
                  v                                       |
       backends/agentcore                                 v
       policies / generation / rates              evidence/observability
                  |
                  v
       AgentCore Gateway native boundary
       Cedar + Dogwood association + TPM/RPM
       (no duplicate interceptor)
```

## Module responsibilities

| Owner | Responsibility |
| --- | --- |
| `contracts` | Immutable Cedar, Dogwood, generated-asset, policy-session, rate-limit, and reference values |
| `authorization/cedar` | Exact action names and Cedar statement rendering |
| `traffic` | Independent target, agent, and user capacity policies |
| `temporal` | Host fallback for internal/local/non-Gateway constraints and durable-history projection |
| `validation` | Generated Gateway schema mirror and official Cedar CLI execution |
| `backends/agentcore` | Explicit-region native control-plane calls and convergence |
| `evidence` | Bounded, privacy-safe decision envelopes |
| `integrations` | Typed mappings to Identity, Contracts, Registry, Gateway, Routing, Orchestration, Durable, and Observability |
| `profiles` | Valid local and production compositions |

## Native AgentCore path

```text
ProductionPolicyProfile (defaults LOG_ONLY)
        |
        +--> AgentCorePolicyBackend.ensure_engine()
        |      list_policy_engine_summaries
        |      get_policy_engine when key comparison is required
        |      create_policy_engine when no compatible engine exists
        |
        +--> AgentCorePolicyBackend.converge()
        |      list_policies
        |      create/update Cedar, Dogwood, or selected generated asset
        |      poll get_policy until ACTIVE or terminal failure
        |
        +--> AgentCorePolicyBackend.generate()
        |      start/get policy generation
        |      list generated assets and findings
        |      never auto-promote
        |
        +--> AgentCoreTrafficBackend.converge()
               list + create/update owned rate-limit IDs
               preserve unrelated Gateway limits

Gateway deployment associates:
  {"arn": policy_engine_arn, "mode": "LOG_ONLY" | "ENFORCE"}
```

Policy-engine CMKs are immutable. If a retained logical engine name references
another key, the backend preserves it and uses a deterministic key-scoped name.
Policy-name conflicts across retained engines use a deterministic engine-scoped
physical name while application references remain stable.

## Native temporal path

```text
caller creates opaque policy session ID
        |
        v
Gateway request header
x-amzn-bedrock-agentcore-policy-session-id
        |
        v
AgentCore Policy (Dogwood, definition.policy)
        |
        +--> records request / response / error events
        +--> evaluates formerly / since / count / sum
        +--> emits TemporalLatency + policy span attributes
        |
        v
Gateway -> Runtime -> Gateway
service-managed WAT propagation, same account + Region
```

Adding or updating a temporal policy invalidates active sessions. A non-
AgentCore network hop must preserve the service-managed WAT; AIGP does
not expose or reinterpret that token. Policy covers supported Gateway tool,
Runtime HTTP, and inference/proxy actions. MCP prompts/resources remain outside
tool-call enforcement and require their own controls.

An HTTP 409 is surfaced as `GatewayPolicySessionInvalidatedError` with a fresh
replacement ID only when the provider code is `ConflictException`. The
transport never retries automatically. The Consumer adapter persists the
replacement with optimistic locking, retries an explicitly idempotent read at
most once, and leaves side-effecting recovery to Durable.

Gateway association changes are not probed until `GetGateway` reports
`READY`/`ACTIVE`; `UPDATE_UNSUCCESSFUL`, poll errors and timeout fail closed.

Native throttle spans land in Transaction Search:

```text
AgentCore Gateway 429/span
        |
        v
aws/spans
        |
        v
CloudWatch Logs metric filter (bounded dimensions)
        |
        v
AgentCore/Gateway/RateLimits alarm
```

The actual bounded dimensions are `GatewayArn`, `LimitKey`, and `Metric`; the
diagram omits them for readability. The filter matches
`aws.agentcore.gateway.throttle.customer.decision = throttled` and never emits
`matched_entry`. A native `AWS/Bedrock-AgentCore` `Throttles` alarm runs beside
the derived diagnostic alarms.

## Host fallback temporal path

```text
application durable records
        |
        v
TemporalHistoryProjector(application action map)
        |
        v
tuple[InvocationEvent]
        |
        v
TemporalPolicy.evaluate()
        |
        +--> PolicyEvidence (best effort, never decision input)
        |
        v
TemporalEnforcementResult
        |
        +--> LOG_ONLY: return would-deny result
        |
        +--> ENFORCE: raise TemporalPolicyDenied
```

The application does not reconstruct success or timestamp semantics. This path
is normally outside Gateway. A consumer may also select it for a verified
provider capability gap, but only when deployment omits the equivalent native
policy; one constraint always has exactly one enforcement owner.

## Integration model

- Identity supplies trusted AgentCore principal types and rate-limit dimensions.
- Contracts validate that target policy references resolve.
- Registry publishes stable policy references but does not evaluate policy.
- Gateway consumes the native association and policy-session header and
  remains the network boundary.
- Routing carries governance references with candidates; it cannot authorize.
- Orchestration supplies action vocabulary only for host fallback actions.
- Durable supplies prior execution records.
- Observability receives bounded result attributes and safe references.

These are composition seams, not hard runtime dependencies, preserving
à-la-carte reuse.

## Certification boundary

Certification is metadata, not runtime middleware. Adapter references resolve
only inside the testing suite; production imports remain independent. The
manifest fingerprints this package and its application-neutral tests, and
declares only provider-to-Policies edges that Policies actively consumes.
