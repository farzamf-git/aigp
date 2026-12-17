# Error table

One table for every error a caller can see on the AIGP request and delivery
paths. Two kinds of rows:

- **AIGP refusals.** Codes AIGP itself decides. The catalogue is
  `agentic_harness.core.refusals.REFUSAL_CATALOGUE`; each code has a short
  reason and links to its row here.
- **AWS errors.** AWS codes and messages pass through unchanged, with their
  request or correlation ID. AIGP never maps, renames or wraps them. These rows
  are filled from the D1 live calls on the non-prod environment; until then
  the section is empty on purpose.

## AIGP refusals

| Error code or message | Layer | Likely cause | Fix |
|---|---|---|---|
| <a id="target_disabled"></a>`TARGET_DISABLED` | Gateway interceptor | Control disabled or paused the target or client | Ask the Control owner to enable the target |
| <a id="control_bundle_invalid"></a>`CONTROL_BUNDLE_INVALID` | Control bundle load; Gateway model route | Schema, digest or approval check failed; or, on a model route, Guardrails are on (`guardrails_default` or Control) but no Guardrail is defined (`guardrail_required_undefined`) | Republish an approved bundle; check its digest; publish a hub Guardrail (`POST /v1/control/guardrails`) |
| <a id="response_withheld"></a>`RESPONSE_WITHHELD` (403, not retryable) | Gateway interceptor | The call ran, but AIGP could not prove its settlement (`settlement_unproven`), or a client retry with the same RPC id and body found no cached answer (`retry_result_unavailable`: the first call is still running, its answer was larger than 64 KiB, or the cache expired) | Do not retry with the same RPC id, because it would pay again; send a new request with a new RPC id |
| <a id="settlement_unavailable"></a>`SETTLEMENT_UNAVAILABLE` (503, retryable) | Budget hold, request side | The budget hold ran out of bounded retries on write contention (`budget_hold_contention`); nothing was dispatched | Retry later; check the budget ledger |
| <a id="binding_quarantined"></a>`BINDING_QUARANTINED` | Hook-up flow, Gateway | The client binding is not yet verified by read-back | Wait for the hook-up flow to verify the binding |
| <a id="admission_denied"></a>`ADMISSION_DENIED` | Gateway interceptor | Identity, scope, route or MCP contract check failed before dispatch | Check the client token scopes and the tool's approved arguments |
| <a id="request_replay"></a>`REQUEST_REPLAY` (409, not retryable) | Gateway interceptor | The native Gateway request ID came back with a different request or after its timeout (`native_request_replay`), or the same JSON-RPC id came with a different body (`rpc_id_reused_with_different_body`). A Gateway retry of the same request continues and is charged once; a client retry with the same RPC id and body gets the cached answer | Send a new request with a new RPC id; the first one is still the only charge |
| <a id="guardrail_blocked"></a>`GUARDRAIL_BLOCKED` | Gateway interceptor, model route | `ApplyGuardrail` returned `GUARDRAIL_INTERVENED` on the prompt or the answer | Change the prompt; the route never falls back after a block |
| <a id="custom_interceptor_denied"></a>`CUSTOM_INTERCEPTOR_DENIED` | Gateway interceptor, custom chain | An `ACTIVE` hub or spoke custom interceptor denied, timed out, failed, changed a field outside its allowlist, or its version's CodeSha256 differs | Find the entry and reason in the "Custom interceptor decision" log line for the request ID; fix or roll back the custom Lambda, or move it to `LOG_ONLY` |
| <a id="evidence_missing"></a>`EVIDENCE_MISSING` | Control, delivery gates | Required evidence for the action is absent | Produce the named evidence, then retry |

## AWS errors (pass through unchanged)

| Error code or message | Layer | Likely cause | Fix |
|---|---|---|---|

Pending live (CTL-5, owner-approved live batch): the Gateway policy publish
path (`POST /v1/control/policies`) returns these AWS refusals unchanged as
`aws_error_code`, `message` and `request_id`. Their rows are added from the
live calls, not guessed:

- `CreatePolicy` or `UpdatePolicy` refused by native validation
  (`FAIL_ON_ANY_FINDINGS`), and a policy that reaches `CREATE_FAILED` with its
  `statusReasons` (np, D2 batch).
- The policy engine's would-deny decision log line for a published policy, found
  by request ID (np, D2 batch; the demo engine is `LOG_ONLY`, so nothing is
  denied).
- The enforced forbid code on one denied tool call (P0 production-profile
  batch, engine `ENFORCE`).
