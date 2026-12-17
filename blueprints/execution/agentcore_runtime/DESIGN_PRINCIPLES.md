# Design principles

1. **A runtime reference is supplied, never discovered.** Registry remains the
   source of catalog and approval behavior.
2. **Hosting is dependency injection.** Application handlers, reserved
   controls, identity restoration, lifecycle hooks, and SDK factories are
   injected.
3. **Protocols remain explicit.** HTTP, MCP, A2A, and AG-UI retain distinct
   contracts even though they share lifecycle and invocation infrastructure.
4. **Imports are inert.** Importing the package performs no SDK initialization,
   credential lookup, network call, telemetry setup, or server startup.
5. **No implicit replay.** A runtime invocation may be side-effecting; the
   direct client disables SDK retries and never invents application retries.
6. **Streams have ownership.** The invoker that receives a streaming response
   consumes, bounds, and closes it before returning.
7. **Telemetry policy is reused, not reimplemented.** The package adapts
   Observability-owned trusted W3C/baggage propagation to AgentCore fields;
   Observability still decides recording and export.
8. **Identity is opaque.** A resolver may restore identity context, but runtime
   code does not authenticate, authorize, or interpret it.
9. **Configuration is pure data.** `RuntimeSpec` validates and serializes; a
   deployment module performs control-plane mutations.
10. **Secrets are references.** Environment variables contain non-sensitive
    configuration only. Secret and credential values belong in managed stores.
11. **Memory remains optional and external.** Runtime records only a mode and an
    opaque binding; storage and retrieval stay in the memory package.
12. **Controls are explicit and ordered.** Health or future operational
    requests bypass business work only when the consumer installs a named
    `RuntimeControl`; core Runtime never assumes another capability is present.
13. **One canonical journey crosses every hop.** Runtime prefers
    `agentic.journey_id`, accepts bounded migration aliases, and never treats
    correlation baggage as authorization evidence.
