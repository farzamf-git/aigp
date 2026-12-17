# Design principles

1. **Contracts precede transport.** Every target declares one component
   contract, and incompatible protocol/contract combinations fail closed.

2. **Authorize before network.** Exact action/resource authorization runs before
   trace injection, signing, or I/O.

3. **Sign the final request.** Identity references and W3C propagation headers
   are present before SigV4 computes the signature.

4. **Credentials are capabilities, not configuration data.** Definitions may
   reference a provider, but never carry access keys, bearer tokens, API keys,
   client secrets, or the AgentCore workload access token.

5. **No implicit replay.** Side-effecting tool and runtime calls are never
   automatically retried. A host may add policy-aware retries only when the
   contract and idempotency semantics permit them.

6. **Telemetry is metadata-only by default.** Spans describe the boundary;
   metrics use bounded dimensions; request and response content is excluded.

7. **Registry catalogs; gateway executes.** Discovery metadata may point to a
   target-definition reference, but registry code does not become a transport,
   policy engine, or contract validator.

8. **Protocols stay explicit.** MCP, Runtime, imported API operations, and
   inference have separate target types and parsers even when one no-protocol
   AgentCore Gateway fronts them.

9. **The host owns infrastructure.** Endpoint selection, control-plane resource
   creation, credential-provider creation, exporters, alarms, and application
   policy remain injected or handled by deployment modules.

10. **Imports are inert.** Importing `agentic_harness.control_plane.gateway` performs no AWS calls,
    credential resolution, network access, or telemetry SDK installation.

11. **Governance is declarative.** Targets reference reusable Cedar and native
    rate policies; the client does not implement a competing local policy engine
    or distributed counter.

12. **Tool exposure only narrows.** Task-scoped selection starts from tools
    already advertised by AgentCore, intersects declarations, trusted tags, and
    per-tool authorization, and never synthesizes or adds a tool.

13. **Limits reject rather than truncate.** A hard exposure limit fails the
    selection deterministically; it never makes authorization depend on list
    ordering.

14. **Selection evidence contains no content.** Hooks receive only bounded
    references, counts, outcomes, and limit flags.

15. **Managed controls are the default.** Native AgentCore IAM/JWT, Identity,
    Policy, credentials, and rate controls form the baseline. Application
    preflight and custom interceptors are explicit extensions, not mandatory
    duplicate enforcement layers.

16. **Folders represent ownership.** Target kinds own their definitions and
    clients; integrations own AgentCore bindings; transport owns wire/signing/
    HTTPS; observability owns Gateway evidence. Compatibility modules contain
    no business logic.
