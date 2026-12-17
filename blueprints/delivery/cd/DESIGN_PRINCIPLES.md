# Design Principles

## 1. Build once, promote exactly

CD consumes a signed immutable CI release. It never rebuilds, retags, resolves
"latest", or substitutes another artifact during promotion. Exact-binding
policies compare every approved and applied deployable by logical identity,
immutable reference, SHA-256 digest, and media type.

## 2. Policy above mechanism

`agentic-cd` decides whether and in what order a release may progress.
`agentic-deployment` and AWS adapters perform the concrete operations. This
separation keeps governance reusable across deployment technologies.

## 3. Every mutation has a reversal plan

Rollback is prepared before candidate deployment by default. A fault after
possible mutation cannot become an ordinary failure; it must prove rollback or
end in the distinct `ROLLBACK_FAILED` state.

## 4. Fail closed at governance boundaries

Verification, authorization and required gates advance only on an explicit
`PASSED` outcome. Missing, malformed, skipped, failed and faulting controls do
not authorize promotion.

## 5. Deterministic orchestration

The state graph is explicit and centrally validated. Gate order comes from an
immutable environment policy. Time and identifier generation are injected so
the same inputs and fake-port outcomes produce the same transition sequence.

## 6. Evidence is part of the result

A promotion is not merely a boolean. The result includes release provenance,
control outcomes, candidate and rollback references, observation evidence,
failure classification and every state transition.

## 7. Opaque references preserve boundaries

CD records deployment, report and resource references without understanding
their AWS or domain-specific shape. Applications retain ownership of topology,
names and service selection.

## 8. Integrate through ports

Identity, policies, evaluation, contracts, FinOps, health, Registry, Gateway,
prompts, guardrails and observability connect through injected protocols. The CD
core does not become a dependency hub that imports every reusable library.

## 9. Safe faults over verbose faults

External failures are classified without copying potentially sensitive
exception messages into long-lived deployment evidence.

## 10. Terminal states are honest

`SUCCEEDED` requires finalization after observation. `ROLLED_BACK` means
restoration completed. `ROLLBACK_FAILED` is never softened into a generic
failure, because it demands a different operational response.

## 11. Certification binds the whole chain

A successful state-machine result is necessary but not sufficient evidence of a
certified release. Before promotion, the signed release binds the exact AIGP
plan, workload adoption, source fingerprint, evaluation evidence,
and release artifact. The signed release independently binds its manifest
digest. After deployment, the adoption layer
independently proves that the signed CI candidate, deployment plan, transition
history, rollback snapshot, deployment verification, and current-source live
matrix all identify that same release.

## 12. Identity-aware does not mean identity-coupled

Applications supply purpose-separated opaque references through
`DeliveryEvidenceContext`. CD can correlate a user/workload-to-release journey
without importing Identity, Observability, Core, or application code.

## 13. Operational mirrors are bounded and non-authoritative

Shared envelopes contain states, outcomes, counts, and classifications. Raw
request identity, correlation IDs, summaries, payloads, provider responses, and
artifact locations stay out. Telemetry faults cannot change promotion.

## 14. Ownership folders are enforcement boundaries

Contracts describe, policy decides, orchestration orders, integrations expose
ports, evidence projects, profiles configure, and compatibility only re-exports.
Implementation must not drift back into flat historical modules.

## 15. Compatibility is explicit and finite

Historical import paths resolve through named facades to owned implementations.
Compatibility never means silently weakening exact artifact policy: consumers
choose `RELEASE_ID` during migration or `EXACT` when they can report the complete
approved/applied artifact set.
