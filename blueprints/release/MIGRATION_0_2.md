# AIGP 0.2 migration

Version `0.2.0` completes the compatibility removals announced during the
`0.1.x` line. The change is intentionally narrow: provider ownership and
privacy-safe evidence APIs become explicit; capability behavior is unchanged.

## Required consumer changes

| Removed surface | Replacement |
| --- | --- |
| Symbols re-exported by `agentic_harness.execution.runtime` | Import from `agentic_harness.execution.runtime.agentcore` |
| `identity_log_fields` and `identity_span_attributes` | Compose `IdentityEvidenceProvider` and call `context()` plus `flat_fields()` |
| `agentic_harness_delivery.ci.jobs` | Import managed-job lifecycle APIs from `agentic_harness.governance.evaluation` |

`agentic_harness.execution.runtime` remains a provider namespace but exports no
provider implementation. This prevents an adopter from selecting AgentCore
implicitly when another runtime provider is intended.

## Consumer gate

Before upgrading:

1. scan source and tests for the removed imports;
2. update the consumer lock to the coordinated Runtime, Delivery and Testing
   `0.2.0` distributions;
3. run package, public-API and adoption certification;
4. run the consumer's local profile; and
5. run provider-live certification for any changed runtime, identity or
   delivery integration.

The checked-in deprecation inventory is validated by repository architecture
tests so retired surfaces cannot silently return.
