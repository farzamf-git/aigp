# Governance domain

Governance packages decide whether work is safe, authorized, healthy,
reviewable, affordable, and releasable: policies, guardrails, HITL, evaluation,
health, and FinOps.

> **Target (plan CTL-3, CTL-5, CTL-7, CTL-9):** Control defines policies, guardrails, evaluations and budgets; Execution enforces them. Demo: guardrails and evaluations off by default, policy engine `LOG_ONLY`. Prod: guardrails and evaluations on, policy engine `ENFORCE`. See [platform planes](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

They build on shared contracts and accept execution/control-plane evidence
through narrow protocols. Optional deployment adapters must not make delivery
mechanics a mandatory governance dependency.
