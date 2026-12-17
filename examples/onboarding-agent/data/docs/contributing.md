# Contributing

Start with the [architecture](blueprints/docs/ARCHITECTURE.md),
[source map](docs/architecture-source-map.md) and relevant capability's
`BOUNDARIES.md`. Keep reusable mechanisms in their owning SDK namespace,
provider implementations behind explicit ports, and business rules in the
consumer application.

## Demo mode

These rules apply when [production/hardening.toml](production/hardening.toml)
says `mode = "demo"`. With `mode = "production"` (`production/switch.sh
production`), the production rules below apply in full. See
[docs/production-hardening.md](docs/production-hardening.md). For routine
changes in demo mode:

Target design note: these demo-mode rules relax the contributor process
only. They are not runtime relaxations. At runtime the demo differs from
production only in the nine approved relaxations of plan section 5.8; any other
demo shortcut is a defect. See [platform planes](docs/platform-planes.html) and
[the plan](docs/ROADMAP.md).

- Keep the change focused, add or update tests only for the area you changed,
  and run `uv run --no-sync pytest -q` (or the affected test files).
- Release, packaging and repository-ceremony tests, receipts, package builds,
  the Go verifier and browser e2e are skipped (the demo profile's `skip_tests`
  and `skip_gate_steps`). `AIGP_FULL_TESTS=1` runs them once without switching.
- A short pull request description of behaviour and checks run is enough;
  evidence labelling and full-gate reports are needed only for a release.
- You need not preserve historical canonical bytes and digests of signed plans
  (see [Contracts and evidence](#contracts-and-evidence)). Runtime digest
  verification is unchanged.
- Never relaxed: secrets and credentials, the secret scan, authorization and
  account checks, and production auth (`oidc`).

## Propose and implement a change (production rules)

1. Describe the concrete problem, affected public contract and expected result.
   Include the capability owner and whether the change affects compatibility,
   authorization, persistence, provider behavior or deployment.
2. Use a branch with a focused scope. Add meaningful boundary or regression
   tests when behavior changes. Keep documentation and generated contracts in
   agreement with the implementation.
3. Run the relevant local checks, then the
   [complete local gate](docs/local-validation.md) for a release candidate.
   Report actual commands, results and limitations. Label controlled and
   provider-live evidence separately.
4. Open a pull request describing the behavior, validation and remaining risks.
   Maintainers review the final diff and its evidence before merging.

No GitHub Actions workflow, paid runner or cloud deployment is required to
contribute. A change must not publish artifacts, provision resources, rotate
credentials or invoke paid business traffic as a side effect of its tests.
Provider-live checks require their own explicitly approved scope.

## Contracts and evidence

- Preserve historical canonical bytes and digests when changing public models.
  New defaults can alter a previously signed plan even when no caller supplies
  the new field. (Waived in demo mode; see [Demo mode](#demo-mode).)
- Use scoped authorization, idempotency and atomic revision checks for
  mutations. Do not infer authority from labels, repository access or UI state.
- Keep unknown outcomes, reserved/committed amounts, usage estimates and
  business verification distinct. Avoid synthetic healthy or zero-cost values.
- Document executable integration seams and missing prerequisites. A registration
  record is not evidence that a provider resource exists.
- Never commit credentials, live tokens, account-specific evidence, private
  operator paths or customer payloads. Use neutral examples and references.

## Licensing and provenance

Submit only material you have authority to contribute. Contributions intended
for inclusion use the project's Apache 2.0 license unless separately identified
terms have been reviewed by maintainers. Do not remove existing notices or
invent copyright ownership.

Identify copied or adapted third-party material, its source, license and required
notices. Dependencies retain their own terms. Changes to licensing, attribution,
package inclusion or generated/vendor assets require explicit review; a
dependency's availability is not a license review.

See [licensing and release checks](docs/licensing.md). There is no copyright
assignment or additional contributor agreement introduced by this guide.
