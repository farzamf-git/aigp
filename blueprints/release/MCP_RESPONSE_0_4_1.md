# SDK 0.4.1 MCP response preservation

This coordinated Runtime, Delivery and Testing patch preserves the actual
AgentCore Gateway MCP request and response bodies. The unchanged MCP output
explicitly contains the native request body or the native response body and
status. HTTP continues to use its documented empty transform.

An explicit unchanged MCP result remains passthrough when composing
interceptors. It cannot suppress a subsequent authorization denial or tool
catalogue filter. Request rewrites continue to reach admission, and all
response settlement and cleanup handlers still run.

The same payload preservation applies to replay and financial-store failure
paths. Missing or invalid native MCP envelopes fail before reservation or
settlement; no empty successful response is synthesized.

The existing signed 0.4.0 artifacts, source receipts and attestations remain
historical release evidence. Adopters must select newly built and verified
0.4.1 artifacts through their normal deployment and source controls.

This patch does not retry a provider request or alter existing reservations,
usage events, uncertain effects or lifecycle fences. Deployment and controlled
tests do not certify a previously uncertain business operation. New ordinary
acceptance requires its own reviewed plan and independent current evidence.

The version metadata is prepared for release. Publication, immutable release
receipts and provider-live acceptance are established separately.
