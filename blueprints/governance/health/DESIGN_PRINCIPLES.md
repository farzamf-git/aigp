# Design principles

1. Liveness is not readiness, reachability, performance, or business quality.
2. An idle agent is healthy; invocation count is never a heartbeat.
3. Missing or stale health evidence is visible and never silently healthy.
4. Stable component/version/target identifiers are correlation keys; tenant,
   principal, request, application, and job identifiers are not metric dimensions.
5. Health probes are side-effect-free and never create application records or
   invoke consumer decisions.
6. Critical and optional dependencies degrade differently.
7. Identity, policy, contract, and guardrail denials are not provider failures
   and never trigger cross-target failover.
8. Telemetry is fail-open; routing and promotion health gates fail closed.
9. Health evidence contains references and reason codes, not prompts, payloads,
   credentials, customer data, or raw provider errors.
10. Runtime self-heartbeats and external request-path probes are complementary;
    neither substitutes for the other.
11. Evidence is isolated by application, opaque tenant reference, environment,
    account, and Region before it reaches storage.
12. New targets may route only within an explicit finite bootstrap lease;
    unknown remains fail-closed after expiry.
13. Draining means alive but not ready and never routable for new work.
14. A parent cannot be healthier than a critical dependency. Cycles and missing
    dependency inventory are explicit failures.
15. Runtime control-plane `READY`, `/ping`, application readiness, business
    correctness, and evaluation quality are different evidence.
16. AWS AgentCore Harness and Runtime Instances are optional subjects, not
    dependencies of the reusable package or the Consumer default topology.
17. Route 53 health checks exist only with an owned DNS failover record; they
    are not a generic service-health mechanism.
