# Design Principles

1. **Cost follows trusted context.** Allocation derives from authenticated
   identity, versioned target definitions, contracts, prompts, and policy—not
   caller-supplied billing labels.
2. **Estimate before dispatch, reconcile after.** Reservations prevent
   concurrent overspend; actual provider usage replaces the estimate.
3. **Unknown is not free.** Missing rates remain explicit and reserve a
   conservative configured amount.
4. **One financial fact, many views.** Durable `UsageEvent` records support
   showback, chargeback, evaluation, optimization, and audit without duplicating
   request-path logic.
5. **Do not confuse controls.** Gateway owns TPM/RPM, routing owns target
   selection, policy owns authorization, and FinOps owns monetary constraints.
6. **Business value needs quality.** Optimize cost per safe, correct completion
   or evaluation-passing run—not raw approval rate or minimum token count.
7. **Bound telemetry cardinality.** Principal, workflow, request, and trace
   references belong in controlled events, never metric dimensions.
8. **Billing remains authoritative.** Operational estimates are reconciled to
   CUR 2.0; FOCUS is the normalized reporting view.
9. **Shared cost is transparent.** Every allocation rule is versioned,
   deterministic, and conserves the source amount.
10. **Security gates are non-negotiable.** Cost pressure cannot bypass
    identity, contracts, policy, guardrails, credentials, or HITL.
11. **Request and billing clocks stay separate.** Invocation admission uses a
    local immutable rate card and atomic ledger; lagging billing APIs never sit
    on the critical path.
12. **AWS is an adapter, not the domain.** Core contracts, arithmetic,
    reservation, and reconciliation remain provider-neutral; AWS clients are
    lazy, injected, and replaceable.
13. **Grouped totals are calculated, not assumed.** Provider response shapes
    are normalized and summed deterministically before comparison.
14. **Applications specialize policy, not mechanics.** Consumer supplies
    business budgets, dimensions, bindings, and rate snapshots while consuming
    the same reusable SDK as any other application.
15. **Compatibility is deliberate.** The root SDK and thin legacy import
    modules preserve callers while ownership-specific packages make extension
    points explicit.
16. **Provider evidence is monotonic.** Concurrent one-second records add to a
    durable aggregate; timeout settlement may retry or correct prior estimates,
    but it cannot erase a late provider observation.
17. **Owned lifecycle is provable.** Deployment creates and removes only
    resources carrying its stable project/environment owner identity; name
    prefixes alone never authorize cleanup.
