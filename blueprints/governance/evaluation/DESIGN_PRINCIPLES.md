# AIGP Evaluation Design Principles

1. **Applications own meaning.** Domain datasets, expected outcomes, privacy
   projections, thresholds, and judge prompts do not belong in a reusable
   platform.
2. **Evaluation owns mechanism.** Bundle execution, provider mechanics,
   asynchronous managed-job lifecycle, campaigns, optimization governance,
   reports, and gates are reusable.
3. **Offline first.** Deterministic evaluation works with no network,
   credentials, SDK, or telemetry backend.
4. **Evidence, not implementation.** Evaluators consume normalized trajectories,
   not framework objects or raw traces.
5. **Determinism before judgment.** Use a model judge only where deterministic
   controls cannot express quality, and calibrate it against human labels.
6. **Allowlist extensions.** Applications add evaluator factories explicitly;
   bundle content never selects arbitrary imports.
7. **One result shape.** Local, AgentCore, and Bedrock results normalize to
   `EvaluationRun` and share the same suite gate.
8. **A bad result is not an outage.** Provider failover applies to inability to
   produce a result, not an unfavorable score.
9. **Publish before enforcing.** Persist and report a failed run before raising
   a terminal gate exception.
10. **One failed evaluator is data.** An evaluator exception becomes a failed
    result while the remaining matrix continues.
11. **Privacy before evaluation transport.** The host redacts and projects
    evidence before it enters this package or a managed provider.
12. **Identity is mandatory for managed work.** Model-backed evaluation uses a
    scoped system identity with least privilege and bounded lifetime. A system
    job binds an attested service principal rather than inheriting a human
    caller, so tenant/user ownership and audit correlation remain complete.
13. **Cross-capability by ports.** Identity, Observability, Health, FinOps, CI/CD,
    Inference, and Routing integrate through protocols and composition.
14. **Campaign data never becomes training data automatically.** Online
    campaigns are read-only against explicitly non-production datasets.
15. **Optimization is proposal, experiment, review, promotion.** No stage may
    collapse into automatic production mutation.
16. **Compatibility stays thin.** Legacy paths re-export ownership modules;
    they do not become alternate implementation homes.
17. **Online evidence is bounded.** A campaign is tied to an exact time range
    and optional run sessions; a reference dataset is never reported as
    executed trace traffic.
18. **Managed encryption is singular.** The application supplies one Evaluation
    CMK and every managed provider receives that same key.
19. **Cleanup is owned evidence.** Deployment deletes only validated,
    owner-discovered resources and exact output prefixes after stable states.
