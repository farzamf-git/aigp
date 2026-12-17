# Design principles

1. AgentCore is the native distributed authorization and traffic authority.
2. No redundant request interceptor may compete with AgentCore identity/policy.
3. Authorization, capacity, budgets, and routing are separate decisions.
4. Identity is consumed, never reimplemented.
5. Policy references are stable, versioned, and validated against contracts.
6. Exact operations and target action groups are modeled separately.
7. Local Cedar validation precedes cloud mutation; AgentCore validation remains
   authoritative.
8. New cloud policy starts in `LOG_ONLY`; `ENFORCE` requires correlated proof.
9. Gateway temporal constraints use native Dogwood policy and explicit policy
   sessions; host history evaluation is limited to non-Gateway actions.
10. Application business policy remains outside the reusable platform.
11. Evidence is privacy-safe, best-effort, and never decision input.
12. AWS clients are created only by explicit backend calls with an explicit
    region; imports remain inert.
13. Integration seams stay typed and optional so consumers can adopt policy
    capabilities à la carte.
14. Generated policy assets require explicit human or automated review and a
    `LOG_ONLY` rollout; generation never implies activation.
